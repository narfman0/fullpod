"""Token art: a generated token ("Elemental Token") has no oracle-cards row —
Scryfall's oracle bulk excludes tokens (`card_data._SKIP_LAYOUTS`), and even if
it didn't, a token's name alone isn't a key: the same name reprints across
sets/colors/power/toughness. Resolved instead by a signature (name, plus
power/toughness for a creature token) against a small, separately-fetched
corpus of every token Scryfall has ever printed, defaulting to the oldest
print — overridable per-player (`auth.UserStore`) and per-deck (`decks.Deck`).

Legal posture unchanged from `card_data.py`/`printings.py`: Scryfall image
URLs, hotlinked at runtime, nothing bundled.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from fullpod_server.card_data import fold_name
from fullpod_server.paths import under

logger = logging.getLogger(__name__)

TOKEN_ART_JSON = under("FULLPOD_TOKEN_ART", "token-art.json")
USER_AGENT = "fullpod/0.1 (+https://github.com/narfman0/fullpod)"
SEARCH = "https://api.scryfall.com/cards/search"


def signature(name: str, power: str | None = None, toughness: str | None = None) -> str:
    """The key art is grouped and overridden by. Most token names are already
    self-describing ("Zombie Token", "Clue Token"), so the name alone narrows
    a lot; power/toughness splits the rest (two different 1/1 and 3/3
    "Elemental Token"s). Non-creature tokens (Clue, Treasure, an emblem-like
    token) have neither, so the name alone is the key."""
    key = fold_name(name).strip().casefold()
    p, t = (power or "").strip(), (toughness or "").strip()
    return f"{key}|{p}/{t}" if (p or t) else key


def _compact(card: dict) -> dict:
    faces = card.get("card_faces") or []
    img = card.get("image_uris") or (faces[0].get("image_uris") if faces else None) or {}
    return {
        "name": card.get("name") or "",
        "power": card.get("power") or (faces[0].get("power") if faces else None) or "",
        "toughness": card.get("toughness") or (faces[0].get("toughness") if faces else None) or "",
        "set": (card.get("set") or "").upper(),
        "set_name": card.get("set_name") or "",
        "collector_number": card.get("collector_number") or "",
        "released_at": card.get("released_at") or "",
        "image": img.get("normal") or img.get("large") or "",
        "image_small": img.get("small") or img.get("normal") or "",
    }


# Scryfall's API rules: 50–100 ms between requests, a 429 for a burst. The
# token walk is ~18 pages back to back (~22 with the flavor names), well past
# the 10 req/s it allows — a local image build hit the 429 on 2026-09-18. One
# process-wide clock keeps every Scryfall walk (this one, the flavor names)
# under the limit, and a 429 is waited out (Retry-After when sent, else a
# growing pause) a few times before it is an error.
PACE_S = 0.1
_RETRIES = 5
_last_request = 0.0
_pace_lock = threading.Lock()


def fetch_json(url: str, *, sleep: Callable[[float], None] = time.sleep) -> dict:
    """GET a Scryfall JSON document, paced and retried per its API rules."""
    global _last_request
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    for attempt in range(_RETRIES):
        with _pace_lock:
            wait = _last_request + PACE_S - time.monotonic()
            if wait > 0:
                sleep(wait)
            _last_request = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == _RETRIES - 1:
                raise
            retry_after = (e.headers.get("Retry-After") or "").strip()
            pause = float(retry_after) if retry_after.isdigit() else 2.0 * (attempt + 1)
            logger.warning("scryfall 429 on %s; retrying in %.0fs", url, pause)
            sleep(pause)
    raise AssertionError("unreachable")


def fetch_token_prints(fetch: Callable[[str], dict] = fetch_json) -> list[dict]:
    """Every token / double-faced-token print Scryfall has, oldest first (so
    the first print seen per signature is already the default)."""
    query = {
        "q": "(layout:token or layout:double_faced_token)",
        "unique": "prints",
        "order": "released",
        "dir": "asc",
    }
    url = f"{SEARCH}?{urllib.parse.urlencode(query)}"
    out: list[dict] = []
    while url:
        page = fetch(url)
        out.extend(_compact(c) for c in page.get("data", []))
        url = page.get("next_page") if page.get("has_more") else None
    return out


def build_token_art(prints: list[dict]) -> dict:
    """{signature: [prints, oldest first]}. A print with no name or no image
    (an unillustrated placeholder, a handful in Scryfall's own data) is
    useless here and dropped."""
    out: dict[str, list[dict]] = {}
    for p in prints:
        if not p["name"] or not p["image"]:
            continue
        out.setdefault(signature(p["name"], p["power"], p["toughness"]), []).append(p)
    return {"version": 1, "signatures": out}


class TokenArtIndex:
    """In-memory: a few thousand rows total, no database earns its keep here.
    Reloads when the file on disk changes (the same staleness check
    `CardIndex` uses), so a rebuilt artifact takes effect without a restart."""

    def __init__(self, path: Path = TOKEN_ART_JSON):
        self.path = path
        self._mtime: float | None = None
        self._signatures: dict[str, list[dict]] = {}
        self._lock = threading.Lock()

    def _ensure_loaded(self) -> None:
        if not self.path.exists():
            return
        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return
        with self._lock:
            if mtime == self._mtime:
                return
            data = json.loads(self.path.read_text())
            self._signatures = data.get("signatures") or {}
            self._mtime = mtime

    def prints(self, name: str, power: str | None = None, toughness: str | None = None) -> list[dict]:
        """Every known print for this token's signature, oldest first; []
        when Scryfall has none (an XMage-only token, or the artifact is
        missing/stale)."""
        self._ensure_loaded()
        return list(self._signatures.get(signature(name, power, toughness), []))

    def default(self, name: str, power: str | None = None, toughness: str | None = None) -> dict | None:
        """The oldest print — the system default before any override."""
        rows = self.prints(name, power, toughness)
        return rows[0] if rows else None

    def count(self) -> int:
        self._ensure_loaded()
        return sum(len(v) for v in self._signatures.values())
