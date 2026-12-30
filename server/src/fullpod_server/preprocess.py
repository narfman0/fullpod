"""Build the derived data artifacts, from one place.

    python -m fullpod_server.preprocess                    # whatever is stale
    python -m fullpod_server.preprocess bulk --force       # a fresh default_cards
    python -m fullpod_server.preprocess engine-cards --force
    python -m fullpod_server.preprocess card-index --bulk /tmp/default-cards.jsonl
    python -m fullpod_server.preprocess coverage --strict     # just the check

One upstream, Scryfall's `default_cards` bulk (`bulk`: two CDN requests, the
only Scryfall API calls anywhere in the product — `scryfall.py`), and four
*seeded* artifacts derived from it and from the engine checkout: read-only at
runtime, rebuilt only here (the data image builds the bulk and the two
code-independent seeds — `Dockerfile.oracle`; the app image builds the card
index and the engine list; `make data` builds everything on a dev box). The
lazy ones — gameplans, AI decks — stay on their runtime paths; they are
per-deck and have no build step to attach to.

The rule this file exists to enforce: **one derivation per artifact.** The
image used to re-implement the engine-card list as a shell grep, which drifted
from `xmage_cards.py` and silently dropped six real cards (`Henzie "Toolbox"
Torre` among them) because the grep couldn't handle Java's escaped quotes —
a deployed box then refused legal decks. Call the function, don't re-derive.

A run with no arguments ends in the one check that spans two artifacts:
`coverage` proves every card the engine implements resolves in the card index,
because the two are refreshed independently and nothing else would notice a
new engine reaching past the card data snapshot.

Each artifact writes `<stem>.meta.json` beside itself: where it came from, when,
and how many rows. `/api/status.version.data` reports it, so "is this stale,
and which snapshot produced it?" is answerable from outside.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path

from fullpod_server import scryfall
from fullpod_server.card_data import CARDS_BULK, DB_PATH, FLAVOR_NAMES_JSON, SCHEMA_VERSION, CardIndex, fold_name
from fullpod_server.paths import mage_root
from fullpod_server.token_art import TOKEN_ART_JSON, build_token_art, token_prints_from_bulk
from fullpod_server.xmage_cards import CACHE as XMAGE_CARDS_CACHE
from fullpod_server.xmage_cards import implemented_cards, off_scryfall_cards, unreleased_cards


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _stamp(
    output: Path,
    *,
    source: str,
    rows: int,
    generator: str,
    source_path: Path | None = None,
    source_modified: str | None = None,
) -> Path:
    """Provenance beside the artifact, so staleness is answerable later.
    `built_at` is when this derivation ran; `source_modified` is the upstream's
    own age — Scryfall's `updated_at` for the bulk and everything derived from
    it (`_snapshot`), else the source file's mtime."""
    meta = output.with_suffix(".meta.json")
    modified = source_modified
    if modified is None and source_path is not None:
        try:
            modified = _iso(source_path.stat().st_mtime)
        except OSError:
            modified = None
    meta.write_text(
        json.dumps(
            {
                "artifact": output.name,
                "source": source,
                "source_modified": modified,
                "rows": rows,
                "generator": generator,
                "built_at": _iso(time.time()),
            },
            indent=1,
        )
        + "\n"
    )
    return meta


def _snapshot(bulk: Path) -> str | None:
    """Which Scryfall snapshot a bulk file is (`updated_at`, from the manifest
    `bulk()` wrote beside it), so every artifact derived from it carries the
    same date; None for a file that arrived some other way."""
    try:
        return json.loads(bulk.with_suffix(".meta.json").read_text(encoding="utf-8")).get("source_modified")
    except (OSError, ValueError):
        return None


# The seeded artifacts, by the name /api/status reports them under.
SEEDED = {
    "cards": DB_PATH,
    "engine_cards": XMAGE_CARDS_CACHE,
    "flavor_names": FLAVOR_NAMES_JSON,
    "token_art": TOKEN_ART_JSON,
}


def provenance(seeded: dict[str, Path] | None = None) -> dict:
    """What the running box's seeded data came from and when — read from the
    `.meta.json` each build stamps beside its artifact. None for an artifact
    with no manifest (built by hand, or before manifests existed). Surfaced
    on `/api/status.version.data` so a stale seed is visible from outside;
    `source_modified` is the Scryfall snapshot's date — the age that matters
    — and `built_at` when the derivation last ran."""
    out: dict = {}
    for key, path in (seeded or SEEDED).items():
        meta = path.with_suffix(".meta.json")
        try:
            doc = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out[key] = None
            continue
        out[key] = {k: doc.get(k) for k in ("source", "source_modified", "rows", "built_at")}
        if doc.get("coverage"):  # only the engine card list has one (`coverage()`)
            out[key]["coverage"] = doc["coverage"]
    return out


# ---- the bulk (Scryfall default_cards, the one upstream) ----


def bulk(output: Path = CARDS_BULK, *, force: bool = False, listing=None, fetch=None) -> int:
    """Download Scryfall's `default_cards` JSONL: every printing, English or
    the printed language when a card exists in only one (~450 MB). Two
    requests — the listing, then the file off the CDN — and the only two the
    product makes to Scryfall's API. The manifest records which snapshot
    (`updated_at`) so the artifacts derived from it can say so too."""
    if output.exists() and not force:
        print(f"bulk: present ({output}); --force to re-download")
        return 0
    entry = (listing or scryfall.bulk_listing)()
    url = entry["jsonl_download_uri"]
    print(f"bulk: downloading {scryfall.DATASET} ({entry.get('updated_at')}) from {url}", flush=True)
    (fetch or scryfall.download)(url, output)
    with open(output, "rb") as f:
        rows = sum(1 for line in f if line.strip() not in (b"", b"[", b"]"))
    assert rows > 50000, f"{output} looks truncated: {rows} lines"
    _stamp(output, source=url, source_modified=entry.get("updated_at"), rows=rows, generator="scryfall.download")
    print(f"bulk: {rows} printings -> {output}")
    return 0


# ---- flavor names (a printing-level field of the bulk) ----

# A Universes Beyond printing can print a card under another name ("Widow-Making
# Infiltrator" is Dauthi Voidwalker in Marvel Universe). Scryfall keeps
# `flavor_name` at the printing level, and decklist sites export it. Generated,
# never committed: it is a compilation of other companies' trademarks, and it
# goes stale with every new crossover set. English only (owner, 2026-09-18):
# the 29 aliases that exist only on non-English printings ("Godzilla, König
# der Monster") are not in default_cards and not wanted.
FLAVOR_GENERATOR = "flavor-names v1"


def flavor_cards_from_bulk(path: Path) -> tuple[list[dict], set[str]]:
    """Every printing with a flavor name, out of the bulk — and every card
    name in it, because an alias must never shadow a real card's name and
    the real card ("Sol Ring") is not itself a flavor-named printing. One
    pass; a line is parsed only far enough for what it carries."""
    flavored, names = [], set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip().rstrip(",")
            if not line or line in "[]":
                continue
            card = json.loads(line)
            if card.get("name"):
                names.add(card["name"])
            if card.get("flavor_name"):
                flavored.append(card)
    return flavored, names


def build_flavor_aliases(cards: list[dict], real_names: set[str] | None = None) -> dict:
    """{flavor name: {name, set, number}}, newest printing wins. A flavor name
    that is also a real card's name is dropped — the index must never shadow a
    real name with an alias (`real_names` is every card name in the bulk; the
    flavor-named printings' own names when not given). Ties break on set and
    collector number so the same input always produces the same file."""
    aliases: dict[str, dict] = {}
    real_names = real_names if real_names is not None else {c["name"] for c in cards if c.get("name")}
    for card in sorted(
        cards, key=lambda c: (c.get("released_at") or "", c.get("set") or "", c.get("collector_number") or "")
    ):
        flavor, name = card.get("flavor_name"), card.get("name")
        if not flavor or not name or flavor == name or flavor in real_names:
            continue
        aliases[flavor] = {
            "name": name,
            "set": (card.get("set") or "").upper(),
            "number": card.get("collector_number") or "",
        }
    return {"version": 1, "aliases": dict(sorted(aliases.items()))}


def flavor_names(output: Path = FLAVOR_NAMES_JSON, *, bulk: Path = CARDS_BULK, force: bool = False) -> int:
    if output.exists() and not force:
        print(f"flavor-names: up to date ({output})")
        return 0
    data = build_flavor_aliases(*flavor_cards_from_bulk(bulk))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    _stamp(
        output,
        source=str(bulk),
        source_path=bulk,
        source_modified=_snapshot(bulk),
        rows=len(data["aliases"]),
        generator=FLAVOR_GENERATOR,
    )
    print(f"flavor-names: {len(data['aliases'])} aliases -> {output}")
    return 0


# ---- engine card list (the XMage checkout's own set definitions) ----


def engine_cards(output: Path = XMAGE_CARDS_CACHE, *, force: bool = False) -> int:
    names = implemented_cards(cache=output, force=force)
    if names is None:
        print(f"engine-cards: no engine sources at {mage_root()} — nothing to derive", file=sys.stderr)
        return 1
    _stamp(output, source=str(mage_root()), rows=len(names), generator="xmage_cards.implemented_cards")
    print(f"engine-cards: {len(names)} names -> {output}")
    return 0


# ---- card index (the bulk -> SQLite + FTS, with every printing) ----


def card_index(
    output: Path = DB_PATH, *, bulk: Path = CARDS_BULK, flavor: Path = FLAVOR_NAMES_JSON, force: bool = False
) -> int:
    index = CardIndex(db_path=output, bulk=bulk, flavor_names=flavor)
    index.build(force=force)
    _stamp(
        output,
        source=str(bulk),
        source_path=bulk,
        source_modified=_snapshot(bulk),
        rows=index.count(),
        generator=f"CardIndex schema v{SCHEMA_VERSION}",
    )
    print(f"card-index: {index.count()} cards -> {output}")
    return 0


# ---- token art (the bulk's token prints, by signature) ----

TOKEN_ART_GENERATOR = "token-art v2"  # v2: from the bulk (v1 walked the search API)


def token_art(output: Path = TOKEN_ART_JSON, *, bulk: Path = CARDS_BULK, force: bool = False) -> int:
    if output.exists() and not force:
        print(f"token-art: up to date ({output})")
        return 0
    data = build_token_art(token_prints_from_bulk(bulk))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    rows = sum(len(v) for v in data["signatures"].values())
    _stamp(
        output,
        source=str(bulk),
        source_path=bulk,
        source_modified=_snapshot(bulk),
        rows=rows,
        generator=TOKEN_ART_GENERATOR,
    )
    print(f"token-art: {rows} prints across {len(data['signatures'])} signatures -> {output}")
    return 0


# ---- coverage: the engine list and the card index describe the same world ----

# The two meet only here. They are refreshed independently — the engine pin
# moves with every engine change, the card data with the weekly oracle image —
# and Scryfall is always ahead of XMage, so the failure that matters is the
# other direction: an engine that implements a set the snapshot predates has
# names that resolve nowhere, and import, validate and the board would each
# find out separately, at runtime, in front of a player. Checked once, here,
# where both artifacts exist: the image build fails and names the cards.
COVERAGE_GENERATOR = "coverage v2"
# How many missing names to print before summarising; a whole missing set is
# hundreds of lines and the first few already say which set it is.
COVERAGE_NAMES_SHOWN = 40


def _listed_cards(cards: Path) -> list[str]:
    """The names in the engine card list artifact, header and comments aside."""
    return [n for n in cards.read_text().splitlines() if n and not n.startswith("#")]


def coverage(
    cards: Path = XMAGE_CARDS_CACHE,
    *,
    db: Path = DB_PATH,
    flavor: Path = FLAVOR_NAMES_JSON,
    strict: bool = False,
    today: date | None = None,
) -> int:
    """Every name the engine implements resolves in the card index, except the
    ones from sets Scryfall's bulk doesn't carry the same way — XMage's own
    unofficial sets and the Arena-only ones (`xmage_cards.off_scryfall_cards`)
    — and the ones only a set that is not out on `today` implements, which are
    named on every run until they resolve (`xmage_cards.unreleased_cards`).
    The counts land in the engine list's manifest, so `/api/status.version.data`
    and the Admin Health heading show the two artifacts moving together.
    `strict` makes an unclassifiable run (no engine sources, so no way to tell
    an unofficial set from a real gap) a failure: the image build passes it."""
    if not cards.exists() or not db.exists():
        print(f"coverage: nothing to check — need both {cards} and {db}", file=sys.stderr)
        return 1
    names = _listed_cards(cards)
    index = CardIndex(db_path=db, flavor_names=flavor)
    unresolved = [n for n in names if index.get(n) is None]
    off = off_scryfall_cards()
    # The day of the check, never the snapshot's date: a stale snapshot must
    # not excuse a set that has come out since, which is the gap this is for.
    early = unreleased_cards(today or datetime.now(UTC).date())
    if off is None or early is None:
        print(
            f"coverage: no engine sources at {mage_root()} — cannot tell XMage's own sets from a real gap",
            file=sys.stderr,
        )
        if strict:
            return 1
        off, early = frozenset(), {}
    waiting = [n for n in unresolved if fold_name(n) not in off and fold_name(n) in early]
    missing = [n for n in unresolved if fold_name(n) not in off and fold_name(n) not in early]
    resolved = len(names) - len(unresolved)
    _stamp_coverage(
        cards,
        implemented=len(names),
        resolved=resolved,
        off_scryfall=len(unresolved) - len(missing) - len(waiting),
        unreleased=len(waiting),
    )
    print(
        f"coverage: {resolved}/{len(names)} implemented cards resolve in the card index"
        f" ({len(unresolved) - len(missing) - len(waiting)} in XMage's own or Arena-only sets,"
        f" {len(waiting)} in sets not yet released, {len(missing)} missing)"
    )
    if waiting:
        shown = ", ".join(f"{n} ({early[fold_name(n)]})" for n in sorted(waiting)[:COVERAGE_NAMES_SHOWN])
        more = f" … and {len(waiting) - COVERAGE_NAMES_SHOWN} more" if len(waiting) > COVERAGE_NAMES_SHOWN else ""
        print(f"coverage: not in the card index yet, and only in a set that is not out: {shown}{more}")
    if not missing:
        return 0
    print(
        f"coverage: {len(missing)} cards the engine implements resolve nowhere in the card index — the engine pin is "
        "ahead of the card data snapshot, or a name is spelled differently (docs/derived-data.md):",
        file=sys.stderr,
    )
    for name in sorted(missing)[:COVERAGE_NAMES_SHOWN]:
        print(f"  {name}", file=sys.stderr)
    if len(missing) > COVERAGE_NAMES_SHOWN:
        print(f"  … and {len(missing) - COVERAGE_NAMES_SHOWN} more", file=sys.stderr)
    return 1


def _stamp_coverage(cards: Path, *, implemented: int, resolved: int, off_scryfall: int, unreleased: int) -> None:
    """Into the engine card list's own manifest, beside its `rows`: the check
    is about that list, and `provenance()` already reads the file."""
    meta = cards.with_suffix(".meta.json")
    try:
        doc = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {"artifact": cards.name}
    doc["coverage"] = {
        "implemented": implemented,
        "resolved": resolved,
        "off_scryfall": off_scryfall,
        "unreleased": unreleased,
        "checked_at": _iso(time.time()),
        "generator": COVERAGE_GENERATOR,
    }
    meta.write_text(json.dumps(doc, indent=1) + "\n")


ARTIFACTS = ("bulk", "flavor-names", "engine-cards", "card-index", "token-art")
# Not an artifact: a check over two of them, run last so `make data` proves
# what it just built.
CHECKS = ("coverage",)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "artifacts",
        nargs="*",
        choices=[*ARTIFACTS, *CHECKS, []],
        help=f"default: all ({', '.join((*ARTIFACTS, *CHECKS))})",
    )
    ap.add_argument("--force", action="store_true", help="rebuild even when the artifact looks current")
    ap.add_argument("--out", type=Path, help="write this artifact here instead of its default path")
    ap.add_argument("--bulk", type=Path, help="the default_cards JSONL to derive from (default: where `bulk` puts it)")
    ap.add_argument(
        "--strict",
        action="store_true",
        help="coverage: fail when the engine sources needed to classify XMage's own sets aren't there",
    )
    args = ap.parse_args(argv)
    wanted = args.artifacts or [*ARTIFACTS, *CHECKS]
    if args.out and len(wanted) != 1:
        ap.error("--out applies to a single artifact")
    source = args.bulk or CARDS_BULK

    rc = 0
    for name in wanted:
        if name == "bulk":
            rc |= bulk(args.out or source, force=args.force)
        elif name == "flavor-names":
            rc |= flavor_names(args.out or FLAVOR_NAMES_JSON, bulk=source, force=args.force)
        elif name == "engine-cards":
            rc |= engine_cards(args.out or XMAGE_CARDS_CACHE, force=args.force)
        elif name == "card-index":
            rc |= card_index(args.out or DB_PATH, bulk=source, force=args.force)
        elif name == "token-art":
            rc |= token_art(args.out or TOKEN_ART_JSON, bulk=source, force=args.force)
        elif name == "coverage":
            rc |= coverage(args.out or XMAGE_CARDS_CACHE, strict=args.strict)
    return rc


if __name__ == "__main__":
    sys.exit(main())
