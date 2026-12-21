"""Token art: a generated token ("Elemental Token") isn't a deckbuildable card
(`card_data._SKIP_LAYOUTS` keeps tokens out of the card index), and a token's
name alone isn't a key: the same name reprints across sets/colors/power/
toughness. Resolved instead by a signature (name, plus power/toughness for a
creature token) against every token print in Scryfall's `default_cards` bulk
(`token_prints_from_bulk`, run by `preprocess.py token-art`), defaulting to
the oldest print — overridable per-player (`auth.UserStore`) and per-deck
(`decks.Deck`).

Legal posture unchanged from `card_data.py`: Scryfall image URLs, hotlinked
at runtime, nothing bundled.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

from fullpod_server.card_data import fold_name
from fullpod_server.paths import under

logger = logging.getLogger(__name__)

TOKEN_ART_JSON = under("FULLPOD_TOKEN_ART", "token-art.json")
TOKEN_LAYOUTS = {"token", "double_faced_token"}


_TOKEN_SUFFIX = re.compile(r"\s+token$", re.IGNORECASE)


# Token-art overrides one account (or one deck) keeps (#118, #122). A deck
# makes a handful of tokens; a player picking art for every token they play
# with is still under this. Past it the oldest pick goes, so a stored row
# stays bounded however many requests set one — and a row stored over it
# under an older cap loads as it is and is trimmed by its next pick.
MAX_OVERRIDES = 50


def set_override(overrides: dict, signature: str, choice: dict | None) -> dict:
    """`overrides` with `signature` set to `choice` (None clears it), newest
    last, and at most `MAX_OVERRIDES` of them."""
    art = {k: v for k, v in overrides.items() if k != signature}
    if choice is not None:
        art[signature] = choice
    while len(art) > MAX_OVERRIDES:
        art.pop(next(iter(art)))
    return art


def signature(name: str, power: str | None = None, toughness: str | None = None) -> str:
    """The key art is grouped and overridden by. The two sides name a token
    differently: XMage says "Beast Token" (673 of its 782 token classes end
    in " Token"), Scryfall says "Beast" — so the suffix comes off, and the
    same rule keys both the build (Scryfall names) and the lookup (the
    board's). The name alone narrows a lot; power/toughness splits the rest
    (a 3/3 and a 4/4 "Beast"). Non-creature tokens (Clue, Treasure) have
    neither, so the name alone is the key."""
    key = _TOKEN_SUFFIX.sub("", fold_name(name).strip()).casefold()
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


def token_prints_from_bulk(path: Path) -> list[dict]:
    """Every token print in a Scryfall `default_cards` JSONL, oldest first (so
    the first print seen per signature is already the default), compacted.
    Ties on release date break on set and collector number, so the same file
    always yields the same order. Lines are pre-screened on the layout string
    before parsing — the bulk is ~100k printings and tokens are ~3k of them."""
    out: list[dict] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if '"layout"' not in line or "token" not in line:
                continue
            card = json.loads(line.strip().rstrip(","))
            if card.get("layout") in TOKEN_LAYOUTS:
                out.append(_compact(card))
    out.sort(key=lambda p: (p["released_at"], p["set"], p["collector_number"]))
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

    def choice(self, sig: str, set_code: str, collector_number: str) -> dict | None:
        """The stored form of an override (#122): the print of token
        signature `sig` with this set and collector number, as the picker
        offered it (`GET /api/tokens/art`), or None when there is no such
        print. What an override keeps comes from here, never from the
        request, so a stored pick is a real print with Scryfall's own image
        URLs and its key a real signature."""
        self._ensure_loaded()
        for p in self._signatures.get(sig, []):
            if p.get("set") == set_code and p.get("collector_number") == collector_number:
                return {
                    "set": p["set"],
                    "collector_number": p["collector_number"],
                    "image": p.get("image") or "",
                    "image_small": p.get("image_small") or "",
                }
        return None

    def default(self, name: str, power: str | None = None, toughness: str | None = None) -> dict | None:
        """The oldest print — the system default before any override."""
        rows = self.prints(name, power, toughness)
        return rows[0] if rows else None

    def count(self) -> int:
        self._ensure_loaded()
        return sum(len(v) for v in self._signatures.values())
