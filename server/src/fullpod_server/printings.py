"""Printings of a card (Moxfield-style "choose your art"), fetched lazily from
Scryfall per oracle id and cached on disk. The card index is oracle-level
(one row per card); printings are only needed when someone opens the picker,
so ~1 request per card ever, not a 2 GB bulk file.

Legal posture unchanged: we store Scryfall image URLs and hotlink at runtime.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

CACHE_DIR = Path(os.environ.get("FULLPOD_PRINTINGS_DIR", str(Path.home() / ".fullpod" / "printings")))
CACHE_TTL = 7 * 86400
USER_AGENT = "fullpod/0.1 (+https://github.com/narfman0/fullpod)"
SEARCH = "https://api.scryfall.com/cards/search"


def _compact(card: dict) -> dict:
    faces = card.get("card_faces") or []
    img = card.get("image_uris") or (faces[0].get("image_uris") if faces else None) or {}
    return {
        "set": (card.get("set") or "").upper(),
        "collector_number": card.get("collector_number") or "",
        "set_name": card.get("set_name") or "",
        "released_at": card.get("released_at") or "",
        "image": img.get("normal") or img.get("large") or "",
        "image_small": img.get("small") or img.get("normal") or "",
        "promo": bool(card.get("promo")),
        "digital": bool(card.get("digital")),
        "full_art": bool(card.get("full_art")),
        "frame_effects": card.get("frame_effects") or [],
        "border_color": card.get("border_color") or "",
        "finishes": card.get("finishes") or [],
        "artist": card.get("artist") or "",
    }


def _fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def fetch_printings(oracle_id: str, fetch: Callable[[str], dict] = _fetch_json) -> list[dict]:
    """All printings for an oracle id, newest first, following pagination."""
    url = f"{SEARCH}?{urllib.parse.urlencode({'q': f'oracleid:{oracle_id}', 'unique': 'prints', 'order': 'released', 'dir': 'desc'})}"
    out: list[dict] = []
    while url:
        page = fetch(url)
        out.extend(_compact(c) for c in page.get("data", []))
        url = page.get("next_page") if page.get("has_more") else None
        if len(out) > 1000:
            break
    return out


class PrintingsCache:
    def __init__(self, cache_dir: Path = CACHE_DIR, fetch: Callable[[str], dict] = _fetch_json, ttl: float = CACHE_TTL):
        self.cache_dir = cache_dir
        self.fetch = fetch
        self.ttl = ttl

    def get(self, oracle_id: str) -> list[dict]:
        assert oracle_id and all(ch.isalnum() or ch == "-" for ch in oracle_id), "bad oracle id"
        path = self.cache_dir / f"{oracle_id}.json"
        if path.exists() and time.time() - path.stat().st_mtime < self.ttl:
            return json.loads(path.read_text())
        rows = fetch_printings(oracle_id, self.fetch)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows))
        return rows
