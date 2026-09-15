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
_LINE_SET = re.compile(r"^(?:SB:\s*)?(\d+)\s+\[([^\]:]+):([^\]]+)\]\s*(.+?)\s*$")
_SUFFIX_COLORS = re.compile(r"\(([WUBRGC]{1,5})\)\s*$")

# 22 of the bundled lists have no "SB:" commander line — the commander sits in
# the mainboard. These are their face commanders (checked against the lists).
KNOWN_COMMANDERS: dict[str, str] = {
    "Animated Army (RG)": "Bello, Bard of the Brambles",
    "Blood Rites (RWB)": "Carmen, Cruel Skymarcher",
    "Corrupting Influence (WBG)": "Ixhel, Scion of Atraxa",
    "Desert Bloom (RGW)": "Yuma, Proud Protector",
    "Eldrazi Unbound (C)": "Zhulodok, Void Gorger",
    "Endless Punishment (BR)": "Valgavoth, Harrower of Souls",
    "Enduring Enchantments (WBG)": "Anikthea, Hand of Erebos",
    "Explorers of the Deep (GU)": "Hakbal of the Surging Soul",
    "Fae Dominion (UB)": "Alela, Cunning Conqueror",
    "Grand Larceny (BUG)": "Gonti, Canny Acquisitor",
    "Jump Scare (GU)": "Zimone, Mystery Unraveler",
    "Legends Legacy (RWB)": "Dihada, Binder of Wills",
    "Mishras Burnished Banner (UBR)": "Mishra, Eminent One",
    "Most Wanted (RWB)": "Olivia, Opulent Outlaw",
    "Peace Offering (GW)": "Ms. Bumbleflower",
    "Planeswalker Party (URW)": "Commodore Guff",
    "Quick Draw (UR)": "Stella Lee, Wild Card",
    "Rebellion Rising (RW)": "Neyali, Suns' Vanguard",
    "Sliver Swarm (WUBRG)": "Sliver Gravemother",
    "Squirreled Away (BG)": "Hazel of the Rootbloom",
    "Urzas Iron Alliance (WUB)": "Urza, Chief Artificer",
    "Virtue and Valor (GW)": "Ellivere of the Wild Court",
}


def _is_commander_card(card: dict) -> bool:
    t = card.get("type_line") or ""
    return "Legendary" in t and ("Creature" in t or "can be your commander" in (card.get("oracle_text") or ""))


def _is_commander_set(code: str) -> bool:
    """Commander-product set codes: OTC, ONC, DSC, LCC, WOC, BLC, BRC, DMC, CLB, CMM, MKC, TDC, NCC, ..."""
    code = code.upper()
    return code in {"CMM", "CLB", "CMR", "C21", "C20", "C19", "C18", "C17", "C16"} or (
        len(code) == 3 and code.endswith("C")
    )


def infer_commander(cards: list[str], lookup) -> str | None:
    """Face commander of a list with no SB: line — the legendary printed in a
    commander-product set with the lowest collector number (face commanders
    are the first cards of those sets). Backup commanders in the same set can
    tie-break wrong (DSC/WOC), which is why KNOWN_COMMANDERS exists."""
    if lookup is None:
        return None
    best: tuple[int, int, str] | None = None
    for raw in cards:
        m = _LINE_SET.match(raw)
        if not m:
            continue
        _, set_code, num, name = m.groups()
        card = lookup(name)
        if not card or not _is_commander_card(card):
            continue
        digits = re.match(r"\d+", num)
        key = (0 if _is_commander_set(set_code) else 1, int(digits.group()) if digits else 9999, name)
        if best is None or key < best:
            best = key
    return best[2] if best else None


def _count(line: str) -> int:
    m = re.match(r"^(?:SB:\s*)?(\d+)", line)
    return int(m.group(1)) if m else 0


def _sb_commander(cards: list[str]) -> str | None:
    for line in cards:
        if line.startswith("SB:"):
            m = _LINE.match(line)
            if m:
                return m.group(1)
    return None


def _commander(name: str, cards: list[str], lookup=None) -> tuple[str | None, bool]:
    """(commander, inferred): from the SB: line, else the known table, else inferred."""
    sb = _sb_commander(cards)
    if sb:
        return sb, False
    names = set(_card_names(cards))
    known = KNOWN_COMMANDERS.get(name)
    if known and known in names:
        return known, True
    return infer_commander(cards, lookup), True


def with_commander_in_sideboard(cards: list[str], commander: str | None) -> list[str]:
    """XMage takes the commander from the sideboard ("SB:" line). Lists that keep
    it in the mainboard would play with an empty command zone: move one copy."""
    if not commander or any(c.startswith("SB:") for c in cards):
        return list(cards)
    out: list[str] = []
    moved = False
    for raw in cards:
        m = _LINE.match(raw)
        if not moved and m and m.group(1) == commander:
            out.append("SB: " + re.sub(r"^\d+", "1", raw.strip()))
            moved = True
        else:
            out.append(raw)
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
            commander, inferred = _commander(data.get("name", ""), cards, lookup)
            colors: set[str] = set()
            if commander and lookup is not None and (card := lookup(commander)):
                colors = set(card.get("color_identity") or [])
            elif m := _SUFFIX_COLORS.search(data.get("name", "")):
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
                    "commander_inferred": inferred,
                    "strategy": data.get("strategy", ""),
                    "colors": "".join(c for c in "WUBRG" if c in colors),
                    "card_count": sum(_count(ln) for ln in cards),
                }
            )
        return out

    def list(self, lookup=None) -> list[dict]:
        if self._cache is None:
            self._lookup = lookup
            self._cache = self._load(lookup) if self.precon_dir.is_dir() else []
        return self._cache

    def get(self, precon_id: str, lookup=None) -> dict | None:
        """Full precon record in the driver's shape: {name, strategy, cards}, with
        the commander guaranteed to be on an SB: line."""
        if not re.fullmatch(r"[A-Za-z0-9._-]+", precon_id):
            return None
        path = self.precon_dir / f"{precon_id}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        cards = data["cards"]
        commander, _ = _commander(data.get("name", ""), cards, lookup or getattr(self, "_lookup", None))
        return {
            "name": data["name"],
            "strategy": data.get("strategy", ""),
            "cards": with_commander_in_sideboard(cards, commander),
            "precon_id": precon_id,
            "commander": commander,
        }

    def ids(self) -> list[str]:
        return [p.stem for p in sorted(self.precon_dir.glob("*.json"))] if self.precon_dir.is_dir() else []
