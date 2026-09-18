"""Build the derived data artifacts, from one place.

    python -m fullpod_server.preprocess                    # whatever is stale
    python -m fullpod_server.preprocess engine-cards --force
    python -m fullpod_server.preprocess card-index --oracle /tmp/oracle.jsonl

Four artifacts are *seeded*: derived from an upstream, read-only at runtime,
and rebuilt only here (the image builds them, `make data` builds them on a dev
box). The lazy ones — printings, gameplans, AI decks — stay on their runtime
paths; they are per-card/per-deck and have no build step to attach to.

The rule this file exists to enforce: **one derivation per artifact.** The
image used to re-implement the engine-card list as a shell grep, which drifted
from `xmage_cards.py` and silently dropped six real cards (`Henzie "Toolbox"
Torre` among them) because the grep couldn't handle Java's escaped quotes —
a deployed box then refused legal decks. Call the function, don't re-derive.

Each artifact writes `<stem>.meta.json` beside itself: where it came from, when,
and how many rows. Nothing consumes that yet; it is what lets a human (or an
admin endpoint) answer "is this stale, and which upstream produced it?".
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from fullpod_server.card_data import DB_PATH, FLAVOR_NAMES_JSON, ORACLE_JSONL, SCHEMA_VERSION, CardIndex
from fullpod_server.paths import mage_root
from fullpod_server.token_art import TOKEN_ART_JSON, build_token_art, fetch_token_prints
from fullpod_server.xmage_cards import CACHE as XMAGE_CARDS_CACHE
from fullpod_server.xmage_cards import implemented_cards

USER_AGENT = "fullpod/0.1 (+https://github.com/narfman0/fullpod)"
SCRYFALL_SEARCH = "https://api.scryfall.com/cards/search"


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _stamp(output: Path, *, source: str, rows: int, generator: str, source_path: Path | None = None) -> Path:
    """Provenance beside the artifact, so staleness is answerable later.
    `built_at` is when this derivation ran — which for the card index in the
    image is every server-code change, since its layer follows `COPY
    server/src` — so the upstream's own age is recorded too: `source_modified` is the source
    file's mtime (for the oracle bulk, when it was downloaded)."""
    meta = output.with_suffix(".meta.json")
    modified = None
    if source_path is not None:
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


# ---- flavor names (Scryfall printings) ----

# A Universes Beyond printing can print a card under another name ("Widow-Making
# Infiltrator" is Dauthi Voidwalker in Marvel Universe). Scryfall keeps
# `flavor_name` at the printing level, so it is in default-cards and never in
# the oracle-cards bulk the card index is built from — and decklist sites export
# it. Generated, never committed: it is a compilation of other companies'
# trademarks, and it goes stale with every new crossover set.
FLAVOR_GENERATOR = "flavor-names v1"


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
    for the card index `source_modified` is the oracle bulk's download
    time — the age that matters — and `built_at` only the last image build."""
    out: dict = {}
    for key, path in (seeded or SEEDED).items():
        meta = path.with_suffix(".meta.json")
        try:
            doc = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out[key] = None
            continue
        out[key] = {k: doc.get(k) for k in ("source", "source_modified", "rows", "built_at")}
    return out


def _fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def flavor_cards_from_api(fetch: Callable[[str], dict] | None = None) -> list[dict]:
    """Every printing with a flavor name (~550 cards, 4 requests)."""
    fetch = fetch or _fetch_json  # resolved here, so a test's stub is never bypassed
    # `include:multilingual` because search defaults to English and a flavor name
    # can be printed in another language ("Godzilla, König der Monster"): without
    # it this path yields 29 fewer aliases than the --bulk path, and the two
    # paths of one generator disagreeing is the bug this module exists to kill.
    query = {"q": "has:flavorname include:multilingual", "unique": "prints", "order": "released"}
    url = f"{SCRYFALL_SEARCH}?{urllib.parse.urlencode(query)}"
    out: list[dict] = []
    while url:
        page = fetch(url)
        out.extend(page.get("data") or [])
        url = page.get("next_page")
    return out


def flavor_cards_from_bulk(path: Path) -> list[dict]:
    """The same rows from a local Scryfall default-cards/all-cards dump. A dump
    is a snapshot: the one vendored in the engine checkout still calls Void
    Beckoner's flavor name "Spacegodzilla, Void Invader" (Scryfall renamed it to
    "…, Death Corona") and misspells "Luca Stadium". Prefer the API."""
    out = []
    with open(path) as f:
        for line in f:
            if '"flavor_name"' not in line:
                continue
            card = json.loads(line.strip().rstrip(","))
            if card.get("flavor_name"):
                out.append(card)
    return out


def build_flavor_aliases(cards: list[dict]) -> dict:
    """{flavor name: {name, set, number}}, newest printing wins. A flavor name
    that is also a real card's name is dropped — the index must never shadow a
    real name with an alias. Ties break on set and collector number so the same
    input always produces the same file (multilingual rows share a date)."""
    aliases: dict[str, dict] = {}
    real_names = {c["name"] for c in cards if c.get("name")}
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


def flavor_names(
    output: Path = FLAVOR_NAMES_JSON,
    *,
    bulk: Path | None = None,
    force: bool = False,
    fetch: Callable[[str], dict] | None = None,
) -> int:
    if output.exists() and not force:
        print(f"flavor-names: up to date ({output})")
        return 0
    cards = flavor_cards_from_bulk(bulk) if bulk else flavor_cards_from_api(fetch)
    data = build_flavor_aliases(cards)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    _stamp(
        output,
        source=str(bulk) if bulk else "scryfall:has:flavorname",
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


# ---- card index (Scryfall oracle bulk -> SQLite + FTS) ----


def card_index(
    output: Path = DB_PATH, *, oracle: Path = ORACLE_JSONL, flavor: Path = FLAVOR_NAMES_JSON, force: bool = False
) -> int:
    index = CardIndex(db_path=output, oracle_jsonl=oracle, flavor_names=flavor)
    index.build(force=force)
    _stamp(
        output,
        source=str(oracle),
        source_path=oracle,
        rows=index.count(),
        generator=f"CardIndex schema v{SCHEMA_VERSION}",
    )
    print(f"card-index: {index.count()} cards -> {output}")
    return 0


# ---- token art (Scryfall's token prints, by signature) ----

TOKEN_ART_GENERATOR = "token-art v1"


def token_art(output: Path = TOKEN_ART_JSON, *, force: bool = False, fetch: Callable[[str], dict] | None = None) -> int:
    if output.exists() and not force:
        print(f"token-art: up to date ({output})")
        return 0
    prints = fetch_token_prints(fetch or _fetch_json)
    data = build_token_art(prints)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    rows = sum(len(v) for v in data["signatures"].values())
    _stamp(output, source="scryfall:layout:token", rows=rows, generator=TOKEN_ART_GENERATOR)
    print(f"token-art: {rows} prints across {len(data['signatures'])} signatures -> {output}")
    return 0


ARTIFACTS = ("flavor-names", "engine-cards", "card-index", "token-art")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("artifacts", nargs="*", choices=[*ARTIFACTS, []], help=f"default: all ({', '.join(ARTIFACTS)})")
    ap.add_argument("--force", action="store_true", help="rebuild even when the artifact looks current")
    ap.add_argument("--out", type=Path, help="write this artifact here instead of its default path")
    ap.add_argument("--bulk", type=Path, help="flavor-names: a local Scryfall default-cards dump instead of the API")
    ap.add_argument("--oracle", type=Path, help="card-index: the oracle-cards bulk to build from")
    args = ap.parse_args(argv)
    wanted = args.artifacts or list(ARTIFACTS)
    if args.out and len(wanted) != 1:
        ap.error("--out applies to a single artifact")

    rc = 0
    for name in wanted:
        if name == "flavor-names":
            rc |= flavor_names(args.out or FLAVOR_NAMES_JSON, bulk=args.bulk, force=args.force)
        elif name == "engine-cards":
            rc |= engine_cards(args.out or XMAGE_CARDS_CACHE, force=args.force)
        elif name == "card-index":
            rc |= card_index(args.out or DB_PATH, oracle=args.oracle or ORACLE_JSONL, force=args.force)
        elif name == "token-art":
            rc |= token_art(args.out or TOKEN_ART_JSON, force=args.force)
    return rc


if __name__ == "__main__":
    sys.exit(main())
