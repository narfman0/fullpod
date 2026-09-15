"""Which cards the XMage engine actually implements.

Scryfall knows ~32k commander-legal cards; XMage implements most but not all
(Universes Beyond gaps, very new sets). A generated deck must only use cards
the engine can load, so the deck generator filters its candidate pool by this
set. Derived from the engine's own set definitions (`SetCardInfo("Name", ...)`
in Mage.Sets) and cached; rebuilt when the sources are newer than the cache.
"""

from __future__ import annotations

import re
from pathlib import Path

from fullpod_server.paths import mage_root, under

CACHE = under("FULLPOD_XMAGE_CARDS", "xmage-cards.txt")
# Java string literal: quotes inside names are escaped (Kongming, \"Sleeping Dragon\").
_SET_CARD = re.compile(r'SetCardInfo\("((?:[^"\\]|\\.)+)"')
# Cache format marker: bump when the derivation changes so stale caches rebuild.
_HEADER = "# fullpod xmage-cards v3 (hidden lists applied, escaped quotes)"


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


def _read_cache(cache: Path, *, require_header: bool = False) -> frozenset[str] | None:
    """The cached names, minus the format header. A cache without the current
    header was written by an older derivation: refuse it when we can rebuild."""
    lines = cache.read_text().splitlines()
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
        names.update(n.replace('\\"', '"') for n in _SET_CARD.findall(path.read_text(errors="replace")))
    names -= hidden_cards()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(_HEADER + "\n" + "\n".join(sorted(names)) + "\n")
    return frozenset(names)


def is_implemented(name: str, implemented: frozenset[str] | None) -> bool:
    if implemented is None:
        return True
    # XMage names split/MDFC cards by their front face.
    return name in implemented or name.split(" // ")[0] in implemented
