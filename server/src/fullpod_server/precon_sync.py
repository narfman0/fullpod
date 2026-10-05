"""The precon registry from MTGJSON — a local authoring CLI, like `deck_gen`.

    uv run python -m fullpod_server.precon_sync            # write what is clean, report the rest
    uv run python -m fullpod_server.precon_sync --check    # only re-validate the committed files

Every published Commander precon (MTGJSON's `DeckList.json`, type "Commander
Deck"; decklists are facts, free data) becomes `server/data/precons/<slug>.json`
in the shape `PreconStore` reads: `{name, set, released, source, strategy,
cards}`, the cards as `N [SET:NUM] Name` with the precon's own printings, every
commander on an `SB:` line, names spelled the engine's way (no diacritics,
split cards `A // B`, other multi-face cards by their front face). A list only
lands when it is 100 cards, has a commander, and every card is in the index
and implemented by the engine (`xmage_cards`); the rest are printed, and
arrive on their own once a later engine pin covers them. `strategy` is kept
from the file already there — the one-liner the pilot and the lobby show is
written by hand, once. The committed files are the record; this is how they
are made and re-checked (`docs/decks.md` "Precons").
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

from fullpod_server.card_data import CardIndex, fold_name
from fullpod_server.decks import slugify
from fullpod_server.paths import under
from fullpod_server.precons import PRECON_DIR, _card_names, _count, _sb_commanders
from fullpod_server.xmage_cards import implemented_cards, is_implemented

MTGJSON = "https://mtgjson.com/api/v5"
CACHE = under("FULLPOD_MTGJSON_CACHE", "mtgjson")
# Not their own precons: Collector's/Display editions and the two Commander
# Anthologies (CMA, CM2) repeat earlier lists with other printings; TD0 is
# MTGO's 2009 theme decks.
_SKIP_CODES = {"TD0", "CMA", "CM2"}
_SKIP_NAMES = re.compile(r"Collector'?s Edition|Display", re.IGNORECASE)
# Layouts the engine names by the whole card; every other multi-face card by
# its front face (`Brazen Borrower`, `Brightcap Badger`).
_WHOLE_NAME_LAYOUTS = {"split", "aftermath"}


def _fetch(path: str, cache: Path, *, refresh: bool = False) -> dict:
    """`MTGJSON/<path>` as parsed JSON, from the cache dir after the first time."""
    local = cache / path
    if refresh or not local.exists():
        local.parent.mkdir(parents=True, exist_ok=True)
        # MTGJSON's CDN refuses urllib's default User-Agent with a 403.
        req = urllib.request.Request(f"{MTGJSON}/{path}", headers={"User-Agent": "fullpod-precon-sync"})
        with urllib.request.urlopen(req, timeout=60) as r:
            local.write_bytes(r.read())
    return json.loads(local.read_text())["data"]


def published_precons(cache: Path, *, refresh: bool = False) -> list[dict]:
    """MTGJSON's Commander precons, oldest first."""
    decks = _fetch("DeckList.json", cache, refresh=refresh)
    rows = [
        d
        for d in decks
        if d["type"] == "Commander Deck" and d["code"] not in _SKIP_CODES and not _SKIP_NAMES.search(d["name"])
    ]
    return sorted(rows, key=lambda d: (d["releaseDate"], d["name"]))


def engine_name(card: dict) -> str:
    """How the engine spells this MTGJSON card entry."""
    name = card["name"]
    if " // " in name and card.get("layout") not in _WHOLE_NAME_LAYOUTS:
        name = card.get("faceName") or name.split(" // ")[0]
    return fold_name(name)


def deck_lines(deck: dict) -> list[str]:
    """The `.dck` lines of an MTGJSON deck: mainboard, then the commanders on
    `SB:` lines. The same printing listed twice (foil and not) is one line."""
    counts: Counter[tuple[str, str, str]] = Counter()
    order: list[tuple[str, str, str]] = []
    for c in deck["mainBoard"]:
        if c.get("side") not in (None, "a"):
            continue
        key = (c["setCode"], c["number"], engine_name(c))
        if key not in counts:
            order.append(key)
        counts[key] += int(c["count"])
    lines = [f"{counts[k]} [{k[0]}:{k[1]}] {k[2]}" for k in order]
    for c in deck["commander"]:
        if c.get("side") in (None, "a"):
            lines.append(f"SB: 1 [{c['setCode']}:{c['number']}] {engine_name(c)}")
    return lines


def problems(cards: list[str], index: CardIndex, engine: frozenset[str] | None) -> list[str]:
    """Why this list may not land, or [] — the invariant every committed file meets."""
    out: list[str] = []
    total = sum(_count(ln) for ln in cards)
    if total != 100:
        out.append(f"{total} cards")
    if not _sb_commanders(cards):
        out.append("no commander")
    unknown = [n for n in _card_names(cards) if index.get(n) is None]
    if unknown:
        out.append("unknown: " + ", ".join(unknown))
    missing = [
        n for n in _card_names(cards) if index.get(n) is not None and not is_implemented(index.get(n)["name"], engine)
    ]
    if missing:
        out.append("not in the engine: " + ", ".join(missing))
    return out


def _existing_by_name(precon_dir: Path) -> dict[str, Path]:
    """Committed files keyed by their normalised name, so a re-sync keeps the
    slug (game specs, table seats and goldens name precons by it)."""
    out: dict[str, Path] = {}
    for path in precon_dir.glob("*.json"):
        name = json.loads(path.read_text()).get("name", path.stem)
        # The mage-bench names carried a colour suffix: "Animated Army (RG)".
        name = re.sub(r"\s*\([WUBRGC]{1,5}\)\s*$", "", name)
        out[_norm(name)] = path
    return out


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def sync(
    precon_dir: Path = PRECON_DIR,
    cache: Path = CACHE,
    *,
    refresh: bool = False,
    write: bool = True,
    out=sys.stdout,
) -> int:
    """Write every clean published precon; print the ones held back. Returns
    the number written (or that would be written)."""
    index = CardIndex()
    index.build()
    engine = implemented_cards()
    if engine is None:
        print("no engine card list (run `make data` or point FULLPOD_XMAGE_CARDS at one)", file=sys.stderr)
        return 0
    existing = _existing_by_name(precon_dir)
    written, held = 0, []
    produced: set[Path] = set()
    for row in published_precons(cache, refresh=refresh):
        deck = _fetch(f"decks/{row['fileName']}.json", cache, refresh=refresh)
        cards = deck_lines(deck)
        path = existing.get(_norm(row["name"])) or precon_dir / f"{slugify(row['name'])}.json"
        why = problems(cards, index, engine)
        if why:
            held.append((row, why))
            continue
        produced.add(path)
        record = {
            "name": row["name"],
            "set": row["code"],
            "released": row["releaseDate"],
            "source": row.get("source") or "",
            "strategy": (json.loads(path.read_text()).get("strategy") if path.exists() else "") or "",
            "cards": cards,
        }
        if write:
            path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
        written += 1
    print(f"{written} precons {'written' if write else 'clean'} to {precon_dir}", file=out)
    for row, why in held:
        print(f"  held back  {row['code']:4} {row['name']}: {'; '.join(why)}", file=out)
    for path in sorted(precon_dir.glob("*.json")):
        if path not in produced:
            print(f"  not from the source (a held-back list, or not a precon): {path.name}", file=out)
    no_strategy = [p.name for p in sorted(produced) if not json.loads(p.read_text()).get("strategy")] if write else []
    for name in no_strategy:
        print(f"  needs a strategy line: {name}", file=out)
    return written


def check(precon_dir: Path = PRECON_DIR, out=sys.stdout) -> int:
    """Re-validate the committed files against the local index and engine
    list (after an engine pin bump). Returns the number of files with problems."""
    index = CardIndex()
    index.build()
    engine = implemented_cards()
    bad = 0
    for path in sorted(precon_dir.glob("*.json")):
        why = problems(json.loads(path.read_text())["cards"], index, engine)
        if why:
            bad += 1
            print(f"  {path.name}: {'; '.join(why)}", file=out)
    print(f"{bad} of {len(list(precon_dir.glob('*.json')))} precons have problems", file=out)
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="only re-validate the committed files")
    ap.add_argument("--dry-run", action="store_true", help="report without writing")
    ap.add_argument("--refresh", action="store_true", help="re-download MTGJSON's files")
    ap.add_argument("--cache", type=Path, default=CACHE, help=f"where MTGJSON's files are kept (default {CACHE})")
    ap.add_argument("--dir", type=Path, default=PRECON_DIR, help="the registry directory")
    args = ap.parse_args(argv)
    if args.check:
        return 1 if check(args.dir) else 0
    sync(args.dir, args.cache, refresh=args.refresh, write=not args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
