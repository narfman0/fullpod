"""The bundled precon decks (spike/mage-bench/data/decks/commander/*.json),
listed for the lobby so anyone can pick a specific one — as the opponent's
deck or as their own — instead of only getting a random one."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fullpod_server.xmage_launch import MAGE_ROOT

PRECON_DIR = MAGE_ROOT / "data" / "decks" / "commander"
_LINE = re.compile(r"^(?:SB:\s*)?\d+\s+(?:\[[^\]]*\]\s*)?(.+?)\s*$")
_SUFFIX_COLORS = re.compile(r"\(([WUBRGC]{1,5})\)\s*$")


def _count(line: str) -> int:
    m = re.match(r"^(?:SB:\s*)?(\d+)", line)
    return int(m.group(1)) if m else 0


def _commander(cards: list[str]) -> str | None:
    for line in cards:
        if line.startswith("SB:"):
            m = _LINE.match(line)
            if m:
                return m.group(1)
    return None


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
            commander = _commander(cards)
            colors: set[str] = set()
            if commander and lookup is not None and (card := lookup(commander)):
                colors = set(card.get("color_identity") or [])
            elif (m := _SUFFIX_COLORS.search(data.get("name", ""))):
                colors = set(m.group(1)) - {"C"}
            elif lookup is not None:
                for name in _card_names(cards)[:60]:
                    card = lookup(name)
                    if card:
                        colors.update(card.get("color_identity") or [])
            out.append(
                {
                    "precon_id": path.stem,
                    "name": data.get("name", path.stem),
                    "commander": commander,
                    "strategy": data.get("strategy", ""),
                    "colors": "".join(c for c in "WUBRG" if c in colors),
                    "card_count": sum(_count(ln) for ln in cards),
                }
            )
        return out

    def list(self, lookup=None) -> list[dict]:
        if self._cache is None:
            self._cache = self._load(lookup) if self.precon_dir.is_dir() else []
        return self._cache

    def get(self, precon_id: str) -> dict | None:
        """Full precon record in the driver's shape: {name, strategy, cards}."""
        if not re.fullmatch(r"[A-Za-z0-9._-]+", precon_id):
            return None
        path = self.precon_dir / f"{precon_id}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        return {"name": data["name"], "strategy": data.get("strategy", ""), "cards": data["cards"], "precon_id": precon_id}
