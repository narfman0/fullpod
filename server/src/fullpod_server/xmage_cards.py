"""Which cards the XMage engine actually implements.

Scryfall knows ~32k commander-legal cards; XMage implements most but not all
(Universes Beyond gaps, very new sets). A generated deck must only use cards
the engine can load, so the deck generator filters its candidate pool by this
set. Derived from the engine's own set definitions (`SetCardInfo("Name", ...)`
in Mage.Sets) and cached; rebuilt when the sources are newer than the cache.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from fullpod_server.xmage_launch import MAGE_ROOT

CACHE = Path(os.environ.get("FULLPOD_XMAGE_CARDS", str(Path.home() / ".fullpod" / "xmage-cards.txt")))
_SET_CARD = re.compile(r'SetCardInfo\("([^"]+)"')


def _sets_dir() -> Path:
    return MAGE_ROOT / "Mage.Sets" / "src" / "mage" / "sets"


def implemented_cards(cache: Path = CACHE) -> frozenset[str] | None:
    """Card names XMage implements, or None when the engine sources aren't present
    (demo mode / tests) — callers then skip the filter."""
    sets_dir = _sets_dir()
    if not sets_dir.is_dir():
        return frozenset(cache.read_text().splitlines()) if cache.exists() else None
    newest = max((p.stat().st_mtime for p in sets_dir.glob("*.java")), default=0)
    if cache.exists() and cache.stat().st_mtime >= newest:
        return frozenset(cache.read_text().splitlines())
    names: set[str] = set()
    for path in sets_dir.glob("*.java"):
        names.update(_SET_CARD.findall(path.read_text(errors="replace")))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text("\n".join(sorted(names)) + "\n")
    return frozenset(names)


def is_implemented(name: str, implemented: frozenset[str] | None) -> bool:
    if implemented is None:
        return True
    # XMage names split/MDFC cards by their front face.
    return name in implemented or name.split(" // ")[0] in implemented
