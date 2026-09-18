"""The bundled precon decks (server/data/precons/*.json), listed for the lobby so
anyone can pick a specific one — as the opponent's deck or as their own —
instead of only getting a random one. The files are written by
`precon_sync` from MTGJSON (`docs/decks.md` "Precons"): 100 cards, the
commander(s) on `SB:` lines, names spelled the engine's way."""

from __future__ import annotations

import json
import re
from pathlib import Path

PRECON_DIR = Path(__file__).resolve().parents[2] / "data" / "precons"
_LINE = re.compile(r"^(?:SB:\s*)?\d+\s+(?:\[[^\]]*\]\s*)?(.+?)\s*$")


def _count(line: str) -> int:
    m = re.match(r"^(?:SB:\s*)?(\d+)", line)
    return int(m.group(1)) if m else 0


def _sb_commanders(cards: list[str]) -> list[str]:
    """XMage takes the commander(s) from the sideboard: every `SB:` line."""
    out = []
    for line in cards:
        if line.startswith("SB:"):
            m = _LINE.match(line)
            if m:
                out.append(m.group(1))
    return out


def _card_names(cards: list[str]) -> list[str]:
    out = []
    for line in cards:
        m = _LINE.match(line)
        if m:
            out.append(m.group(1))
    return out


class PreconStore:
    def __init__(self, precon_dir: Path = PRECON_DIR):
        self.precon_dir = precon_dir
        self._cache: list[dict] | None = None

    def _load(self, lookup) -> list[dict]:
        out: list[dict] = []
        for path in sorted(self.precon_dir.glob("*.json")):
            data = json.loads(path.read_text())
            cards = data.get("cards") or []
            commanders = _sb_commanders(cards)
            colors: set[str] = set()
            if lookup is not None:
                for name in commanders or _card_names(cards)[:60]:
                    if card := lookup(name):
                        colors.update(card.get("color_identity") or [])
            out.append(
                {
                    "precon_id": path.stem,
                    "name": data.get("name", path.stem),
                    "commander": commanders[0] if commanders else None,
                    "commanders": commanders,
                    "set": data.get("set", ""),
                    "released": data.get("released", ""),
                    "strategy": data.get("strategy", ""),
                    "colors": "".join(c for c in "WUBRG" if c in colors),
                    "card_count": sum(_count(ln) for ln in cards),
                }
            )
        # Newest release first: the sets read as groups in a long list.
        out.sort(key=lambda r: (r["released"], r["name"]), reverse=True)
        return out

    def list(self, lookup=None) -> list[dict]:
        if self._cache is None:
            self._cache = self._load(lookup) if self.precon_dir.is_dir() else []
        return self._cache

    def get(self, precon_id: str, lookup=None) -> dict | None:
        """Full precon record in the driver's shape: {name, strategy, cards}, the
        commander(s) on `SB:` lines as the file has them."""
        if not re.fullmatch(r"[A-Za-z0-9._-]+", precon_id):
            return None
        path = self.precon_dir / f"{precon_id}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        commanders = _sb_commanders(data["cards"])
        return {
            "name": data["name"],
            "strategy": data.get("strategy", ""),
            "cards": list(data["cards"]),
            "precon_id": precon_id,
            "commander": commanders[0] if commanders else None,
            "commanders": commanders,
        }

    def ids(self) -> list[str]:
        return [p.stem for p in sorted(self.precon_dir.glob("*.json"))] if self.precon_dir.is_dir() else []
