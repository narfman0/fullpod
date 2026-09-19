"""The golden deck registry: curated AI opponents that live in the repo
(`server/data/golden/*.json`), like the precons next to them.

A golden deck is a decklist **and** the hand-reviewed gameplan keyed to it —
anything carrying only the list is an input, never the record. The file:

    {"name", "bracket": 1-5, "archetype", "notes", "provenance",
     "cards": ["1 [SET:NUM] Name", ..., "SB: 1 [SET:NUM] Commander"],
     "gameplan": "## Deck identity\\n…", "gameplan_hash": "<decklist hash>"}

`deck_gen` writes candidates here, a person reviews and commits them, and
`problems()` is what CI holds every committed file to (docs/golden-decks.md).
Nothing generates at runtime: a game gets this list and this plan or it gets
neither.
"""

from __future__ import annotations

import json
import random
import re
from pathlib import Path

from fullpod_server.brackets import estimate_bracket, rules_for
from fullpod_server.gameplan import decklist_hash, entries_from_dck, validate_plan
from fullpod_server.precons import _card_names, _count, _sb_commanders
from fullpod_server.xmage_cards import is_implemented

GOLDEN_DIR = Path(__file__).resolve().parents[2] / "data" / "golden"
# What an author fills in; the rest of a record is derived from the list.
REQUIRED = ("name", "bracket", "archetype", "notes", "provenance", "cards", "gameplan", "gameplan_hash")


def slug_ok(slug: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug))


def dck_text(record: dict) -> str:
    return "\n".join(record["cards"]) + "\n"


def as_record(slug: str, data: dict, lookup=None) -> dict:
    """One file in the registry shape the API serves (`shapes.AIDeckRecord`),
    so a golden deck reads, clones and seats exactly as a generated one."""
    entries = entries_from_dck(data["cards"])
    commanders = _sb_commanders(data["cards"])
    colors: set[str] = set()
    if lookup is not None:
        for name in commanders:
            if card := lookup(name):
                colors.update(card.get("color_identity") or [])
    return {
        "deck_id": slug,
        "golden": True,
        "name": data.get("name", slug),
        "commander": commanders[0] if commanders else "",
        "commanders": commanders,
        "bracket": int(data.get("bracket") or 0),
        "archetype": data.get("archetype", ""),
        "notes": data.get("notes", ""),
        "provenance": data.get("provenance", ""),
        "colors": "".join(c for c in "WUBRG" if c in colors),
        "created": 0.0,
        "cards": [{"name": name, "count": count} for count, name in entries],
        "dck": dck_text(data),
        "gameplan": data.get("gameplan", ""),
        "gameplan_hash": data.get("gameplan_hash", ""),
    }


class GoldenDeckStore:
    """The committed golden decks, read from disk. Same standing as
    `PreconStore`: the files are the record, nothing is written at runtime."""

    def __init__(self, golden_dir: Path = GOLDEN_DIR):
        self.golden_dir = golden_dir

    def _files(self) -> list[Path]:
        """Only slug-named files are records: an unreviewed draft the CLI left
        beside one (`<slug>.candidate.json`) is a file in the directory, never
        a deck a seat can be given. `check` still reads everything and says so."""
        if not self.golden_dir.is_dir():
            return []
        return sorted(p for p in self.golden_dir.glob("*.json") if slug_ok(p.stem))

    def list(self, lookup=None) -> list[dict]:
        """Registry rows (`shapes.AIDeckSummary` + `golden`), by bracket then name."""
        rows = [as_record(p.stem, json.loads(p.read_text()), lookup) for p in self._files()]
        for r in rows:
            for key in ("cards", "dck", "gameplan"):
                r.pop(key)
        return sorted(rows, key=lambda r: (r["bracket"], r["name"]))

    def get(self, deck_id: str, lookup=None) -> dict | None:
        if not slug_ok(deck_id):
            return None
        path = self.golden_dir / f"{deck_id}.json"
        return as_record(deck_id, json.loads(path.read_text()), lookup) if path.exists() else None

    def ids(self) -> list[str]:
        return [p.stem for p in self._files()]

    def random_for_bracket(self, bracket: int, rng: random.Random, lookup=None) -> dict | None:
        """A golden opponent at this bracket, or None — the caller falls back
        to the generated registry."""
        candidates = [r["deck_id"] for r in self.list() if r["bracket"] == bracket]
        return self.get(rng.choice(candidates), lookup) if candidates else None


# ---- validation (CI, and the authoring CLI's `--check`) --------------------


def problems(data: dict, index=None, engine: frozenset[str] | None = None) -> list[str]:
    """Why this file may not be a golden deck, or [] — the invariant every
    committed record meets. Without `index` only the half that needs no card
    data is checked (the structure, and that the plan is current for the
    list); that half runs in CI, the rest is `deck_gen --check` on a machine
    with `make data` behind it."""
    out: list[str] = []
    for field in REQUIRED:
        if not data.get(field):
            out.append(f"no {field}")
    cards = data.get("cards") or []
    total = sum(_count(ln) for ln in cards)
    if total != 100:
        out.append(f"{total} cards")
    if not _sb_commanders(cards):
        out.append("no commander")
    bracket = data.get("bracket")
    if bracket not in range(1, 6):
        out.append(f"bracket {bracket!r} is not 1-5")
    entries = entries_from_dck(cards)
    if data.get("gameplan"):
        if missing := validate_plan(data["gameplan"]):
            out.append("gameplan is missing sections: " + ", ".join(missing))
        if data.get("gameplan_hash") != decklist_hash(entries):
            out.append("gameplan was reviewed against another list (hash is stale) — re-review it")
    if index is None:
        return out
    unknown = [n for n in _card_names(cards) if index.get(n) is None]
    if unknown:
        out.append("unknown: " + ", ".join(unknown))
    missing_in_engine = [
        n for n in _card_names(cards) if index.get(n) is not None and not is_implemented(index.get(n)["name"], engine)
    ]
    if missing_in_engine:
        out.append("not in the engine: " + ", ".join(missing_in_engine))
    if bracket in range(1, 6):
        estimate = estimate_bracket(entries, index.get)
        # The estimator reads a list's ceiling, not its floor: a bracket-3
        # deck may well estimate at 1. What CI catches is a deck that has
        # drifted *above* what it claims — that is the seat a table gets.
        if estimate["bracket"] > bracket:
            out.append(f"estimates at bracket {estimate['bracket']}, not {bracket}: {'; '.join(estimate['reasons'])}")
        allowed = rules_for(bracket)["max_game_changers"]
        if len(estimate["game_changers"]) > allowed:
            out.append(
                f"{len(estimate['game_changers'])} game changers (bracket {bracket} allows {allowed}): "
                + ", ".join(estimate["game_changers"])
            )
    return out


def check(golden_dir: Path = GOLDEN_DIR, index=None, engine: frozenset[str] | None = None, out=None) -> int:
    """Re-validate every committed golden deck. Returns the number with problems."""
    import sys

    out = out or sys.stdout
    files = sorted(golden_dir.glob("*.json")) if golden_dir.is_dir() else []
    # A draft the CLI parked beside a committed deck is named, not validated:
    # it is someone's work in progress, not a record that has drifted.
    drafts = [p for p in files if ".candidate" in p.stem]
    for path in drafts:
        print(f"  {path.name}: an unreviewed draft, not a golden deck — diff it, then move it over", file=out)
    files = [p for p in files if p not in drafts]
    bad = 0
    for path in files:
        why = problems(json.loads(path.read_text()), index, engine)
        if not slug_ok(path.stem):
            why = [*why, "file name is not a slug"]
        if why:
            bad += 1
            print(f"  {path.name}: {'; '.join(why)}", file=out)
    print(f"{bad} of {len(files)} golden decks have problems", file=out)
    return bad
