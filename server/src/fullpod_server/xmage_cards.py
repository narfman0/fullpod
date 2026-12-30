"""Which cards the XMage engine actually implements.

Scryfall knows ~32k commander-legal cards; XMage implements most but not all
(Universes Beyond gaps, very new sets). A generated deck must only use cards
the engine can load, so the deck generator filters its candidate pool by this
set. Derived from the engine's own set definitions (`SetCardInfo("Name", ...)`
in Mage.Sets) and cached; rebuilt when the sources are newer than the cache.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from fullpod_server.card_data import fold_name
from fullpod_server.paths import mage_root, under

CACHE = under("FULLPOD_XMAGE_CARDS", "xmage-cards.txt")
# Java string literal: quotes inside names are escaped (Kongming, \"Sleeping Dragon\").
_SET_CARD = re.compile(r'SetCardInfo\("((?:[^"\\]|\\.)+)"')
_LINE_COMMENT = re.compile(r"^\s*//")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
# A set's own not-yet-implemented cards: listed, then dropped before the DB is
# built — `private static final List<String> unfinished = Arrays.asList(...)`
# and `cards.removeIf(setCardInfo -> unfinished.contains(setCardInfo.getName()))`.
_UNFINISHED = re.compile(r"List<String>\s+unfinished\s*=\s*Arrays\.asList\((.*?)\);", re.DOTALL)
_UNFINISHED_APPLIED = re.compile(r"cards\.removeIf\([^;]*unfinished\.contains")
# Cache format marker: bump when the derivation changes so stale caches rebuild.
_HEADER = "# fullpod xmage-cards v4 (comments and per-set unfinished lists skipped)"
# The set's own type, out of its `super(..., SetType.X)` constructor call.
_SET_TYPE = re.compile(r"SetType\.([A-Z_]+)")
# Set types whose cards Scryfall's `default_cards` bulk doesn't carry the way
# the card index keeps it, so a name from one of them resolving nowhere is
# expected rather than a gap (`preprocess.py coverage`): XMage's own unofficial
# sets (the fan-made Star Wars set, the Arena tutorial cards — Scryfall has
# never heard of them) and Arena-only sets (Alchemy rebalances, the new-player
# decks — Scryfall has them, the index drops `games` without paper or mtgo;
# `card_data._keep_printing`).
OFF_SCRYFALL_SET_TYPES = frozenset({"CUSTOM_SET", "MAGIC_ARENA"})
# Sets XMage types as paper that Scryfall carries as Arena-only, by the set code
# in the constructor: Mystery Booster Commander Edition is `SUPPLEMENTAL` in
# XMage and a digital `draft_innovation` set on Scryfall, so a card printed
# only there and in Alchemy (Case of the Lost Witness) has no printing the
# index keeps. Same reason as MAGIC_ARENA, one set at a time.
OFF_SCRYFALL_SET_CODES = frozenset({"MBC"})
# The set code, the constructor's second string argument.
_SET_CODE = re.compile(r'super\(\s*"[^"]*"\s*,\s*"([^"]+)"')
# The set's release date, the constructor's third argument.
_SET_DATE = re.compile(r"ExpansionSet\.buildDate\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)")


def _sets_dir() -> Path:
    return mage_root() / "Mage.Sets" / "src" / "mage" / "sets"


def hidden_cards() -> frozenset[str]:
    """Names the engine lists in a set file but then drops before the card DB
    is built — today XMage's mutate cards (`ExpansionSet.HIDE_MUTATE_CARDS`,
    `MUTATE_CARD_NAMES`; the set files call `cards.removeIf(...)`). A deck
    with one of these fails to load with "Card not found", so they count as
    unimplemented here."""
    src = mage_root() / "Mage" / "src" / "main" / "java" / "mage" / "cards" / "ExpansionSet.java"
    if not src.exists():
        return frozenset()
    text = src.read_text(errors="replace")
    if not re.search(r"HIDE_MUTATE_CARDS\s*=\s*true", text):
        return frozenset()
    m = re.search(r"MUTATE_CARD_NAMES\s*=\s*new HashSet<>\(Arrays\.asList\((.*?)\)\);", text, re.DOTALL)
    return frozenset(re.findall(r'"([^"]+)"', m.group(1))) if m else frozenset()


def _live(java: str) -> str:
    """The file without its comments — a commented-out `SetCardInfo` line is a
    card someone started and shelved, and a mention of `SetType.SUPPLEMENTAL`
    in a comment is not the set's type (Unfinity has both)."""
    return "\n".join(line for line in _BLOCK_COMMENT.sub("", java).splitlines() if not _LINE_COMMENT.match(line))


def _off_scryfall_set(live: str) -> bool:
    m, code = _SET_TYPE.search(live), _SET_CODE.search(live)
    return bool((m and m.group(1) in OFF_SCRYFALL_SET_TYPES) or (code and code.group(1) in OFF_SCRYFALL_SET_CODES))


def off_scryfall_cards() -> frozenset[str] | None:
    """Folded names the engine implements *only* in sets Scryfall's bulk
    doesn't carry the same way (`OFF_SCRYFALL_SET_TYPES`), or None when the
    engine sources aren't present. A name a real set also implements is not in
    here: it must resolve like any other."""
    sets_dir = _sets_dir()
    if not sets_dir.is_dir():
        return None
    off: set[str] = set()
    on: set[str] = set()
    for path in sets_dir.glob("*.java"):
        java = path.read_text(errors="replace")
        (off if _off_scryfall_set(_live(java)) else on).update(set_cards(java))
    return frozenset(fold_name(n) for n in off - on)


def unreleased_cards(today: date) -> dict[str, str] | None:
    """Folded names the engine implements in a real set that is not out on
    `today` and in no real set that is, each with that set's code and date
    ("NAC, 2027-02-05"); None when the engine sources aren't present. XMage
    lists cards from previews, sometimes before Scryfall carries them, and a
    card nobody can own yet resolving nowhere is not a gap (`preprocess.py
    coverage`). A reprint is in a released set, so it is not in here; a set
    whose date this cannot read counts as out."""
    sets_dir = _sets_dir()
    if not sets_dir.is_dir():
        return None
    early: dict[str, str] = {}
    out: set[str] = set()
    for path in sorted(sets_dir.glob("*.java")):
        java = path.read_text(errors="replace")
        live = _live(java)
        if _off_scryfall_set(live):
            continue
        when, code = _SET_DATE.search(live), _SET_CODE.search(live)
        try:
            released = date(*(int(g) for g in when.groups())) if when else None
        except ValueError:
            released = None
        if released is None or released <= today:
            out.update(set_cards(java))
            continue
        for name in set_cards(java):
            early.setdefault(name, f"{code.group(1) if code else path.stem}, {released.isoformat()}")
    return {fold_name(n): where for n, where in early.items() if n not in out}


def _read_cache(cache: Path, *, require_header: bool = False) -> frozenset[str] | None:
    """The cached names, minus the format header. A cache without the current
    header was written by an older derivation: refuse it when we can rebuild."""
    lines = [fold_name(ln) for ln in cache.read_text().splitlines()]
    if lines and lines[0] == _HEADER:
        return frozenset(lines[1:])
    return None if require_header else frozenset(lines)


def implemented_cards(cache: Path = CACHE, *, force: bool = False) -> frozenset[str] | None:
    """Card names XMage implements, or None when the engine sources aren't present
    (demo mode / tests) — callers then skip the filter. `force` rederives from
    the sources even when the cache looks current (image build; see
    `preprocess.py` — this function is the only derivation of this list)."""
    sets_dir = _sets_dir()
    if not sets_dir.is_dir():
        # No sources: the image seeds this file at build time (`preprocess.py`).
        return _read_cache(cache) if cache.exists() else None
    newest = max((p.stat().st_mtime for p in sets_dir.glob("*.java")), default=0)
    if not force and cache.exists() and cache.stat().st_mtime >= newest:
        names = _read_cache(cache, require_header=True)
        if names is not None:
            return names
    names: set[str] = set()
    for path in sets_dir.glob("*.java"):
        names |= set_cards(path.read_text(errors="replace"))
    names -= hidden_cards()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(_HEADER + "\n" + "\n".join(sorted(names)) + "\n")
    # The set `is_implemented` matches against is folded (one engine name,
    # "Chicken à la King", carries a mark); the cache keeps the engine's text.
    return frozenset(fold_name(n) for n in names)


def set_cards(java: str) -> set[str]:
    """The names one set file puts in the card DB: its live `SetCardInfo`
    lines (a commented-out line is a card someone started and shelved —
    `//cards.add(new SetCardInfo("Psychic Paper", ...` — and 250 of those
    used to count as implemented), minus the set's `unfinished` list when the
    file applies one. A name another set implements stays in through that set."""
    live = _live(java)
    names = {n.replace('\\"', '"') for n in _SET_CARD.findall(live)}
    if (m := _UNFINISHED.search(live)) and _UNFINISHED_APPLIED.search(live):
        names -= {n.replace('\\"', '"') for n in re.findall(r'"((?:[^"\\]|\\.)+)"', m.group(1))}
    return names


def is_implemented(name: str, implemented: frozenset[str] | None) -> bool:
    if implemented is None:
        return True
    # XMage names split/MDFC cards by their front face, and every card without
    # diacritics (`Lorien Revealed`); the index keeps Scryfall's marks.
    name = fold_name(name)
    return name in implemented or name.split(" // ")[0] in implemented
