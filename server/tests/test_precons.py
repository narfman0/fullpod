"""Precon listing/lookup for the lobby, the bundled registry's invariants, and
the parts of `precon_sync` that don't need the network."""

import json
import re
from collections import Counter

from fullpod_server.card_data import fold_name
from fullpod_server.gameplan import MAX_PLAN_CHARS, decklist_hash, entries_from_dck, validate_plan
from fullpod_server.precon_sync import deck_lines, engine_name, problems, slugify
from fullpod_server.precons import PLAN_DIR, PRECON_DIR, PreconStore, _card_names, _count, _sb_commanders


def _write(d, stem, name, cards, strategy="s", **extra):
    (d / f"{stem}.json").write_text(json.dumps({"name": name, "strategy": strategy, "cards": cards, **extra}))


def test_list_and_get(tmp_path):
    _write(
        tmp_path,
        "evasive",
        "Evasive Maneuvers",
        ["1 [C13:67] Wonder", "36 [C13:1] Island", "SB: 1 [C13:186] Derevi, Empyrial Tactician"],
        set="C13",
        released="2013-11-01",
    )
    _write(tmp_path, "army-rg", "Animated Army", ["1 [X:1] Goblin Guide", "59 [X:2] Mountain"], released="2024-08-02")
    lookup = {"Derevi, Empyrial Tactician": {"color_identity": ["G", "W", "U"]}}.get
    store = PreconStore(tmp_path)
    rows = {r["precon_id"]: r for r in store.list(lookup)}
    assert rows["evasive"]["commander"] == "Derevi, Empyrial Tactician"
    assert rows["evasive"]["commanders"] == ["Derevi, Empyrial Tactician"]
    assert rows["evasive"]["colors"] == "WUG" and rows["evasive"]["card_count"] == 38
    assert (rows["evasive"]["set"], rows["evasive"]["released"]) == ("C13", "2013-11-01")
    assert rows["army-rg"]["commander"] is None and rows["army-rg"]["commanders"] == []
    assert rows["army-rg"]["colors"] == "" and rows["army-rg"]["card_count"] == 60
    # newest release first
    assert [r["precon_id"] for r in store.list(lookup)] == ["army-rg", "evasive"]
    rec = store.get("evasive")
    assert (
        rec["name"] == "Evasive Maneuvers" and rec["cards"][0] == "1 [C13:67] Wonder" and rec["precon_id"] == "evasive"
    )
    assert rec["commander"] == "Derevi, Empyrial Tactician"
    assert store.get("../../etc/passwd") is None and store.get("nope") is None


def test_partners_are_both_commanders(tmp_path):
    _write(
        tmp_path,
        "p",
        "Partners",
        ["98 [X:1] Island", "SB: 1 [X:2] Okaun, Eye of Chaos", "SB: 1 [X:3] Zndrsplt, Eye of Wisdom"],
    )
    row = PreconStore(tmp_path).list()[0]
    assert row["commanders"] == ["Okaun, Eye of Chaos", "Zndrsplt, Eye of Wisdom"]
    assert row["commander"] == "Okaun, Eye of Chaos"


def test_missing_dir_lists_nothing(tmp_path):
    assert PreconStore(tmp_path / "none").list() == []


# ---- the bundled registry: what `precon_sync` guarantees for every file ----

_DCK_LINE = re.compile(r"^(SB: )?\d+ \[[A-Z0-9]+:[^\]]+\] \S.*$")


def test_every_bundled_precon_is_a_complete_commander_deck():
    """100 cards, at least one commander on an `SB:` line, `.dck` lines the
    engine's importer accepts, names spelled its way (no diacritics), and the
    provenance fields the lobby shows. Card-by-card checks against the index
    and the engine list are the sync's (`precon_sync --check`); they need the
    real data."""
    files = sorted(PRECON_DIR.glob("*.json"))
    assert len(files) >= 139
    names: Counter[str] = Counter()
    for path in files:
        data = json.loads(path.read_text())
        cards = data["cards"]
        assert sum(_count(ln) for ln in cards) == 100, path.name
        assert _sb_commanders(cards), f"{path.name}: no commander"
        assert all(_DCK_LINE.match(ln) for ln in cards), path.name
        assert all(fold_name(n) == n for n in _card_names(cards)), f"{path.name}: accented name"
        assert data["strategy"], f"{path.name}: no strategy line"
        assert data["set"] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["released"]), path.name
        assert path.stem == slugify(path.stem), path.name
        names[data["name"]] += 1
    assert [n for n, k in names.items() if k > 1] == []


# The three sets that ship two new legends per deck: the face commander on the
# box and a second one in the mainboard, so seating the wrong one is invisible
# in a 100-card list (and was the old fallback's failure mode — it took the
# lowest collector number, and here the backup is often numbered lower:
# Kianne DSC:2 against Zimone DSC:8). The face commander of every published
# deck of these sets, held-back ones included, so a deck that lands on a later
# engine pin is checked the day it arrives (`docs/decks.md` "Precons").
FACE_COMMANDERS = {
    "Death Toll": "Winter, Cynical Opportunist",
    "Endless Punishment": "Valgavoth, Harrower of Souls",
    "Jump Scare!": "Zimone, Mystery Unraveler",
    "Miracle Worker": "Aminatou, Veil Piercer",
    "Fae Dominion": "Tegwyll, Duke of Splendor",
    "Virtue and Valor": "Ellivere of the Wild Court",
    "Eldrazi Unbound": "Zhulodok, Void Gorger",
    "Enduring Enchantments": "Anikthea, Hand of Erebos",
    "Planeswalker Party": "Commodore Guff",
    "Sliver Swarm": "Sliver Gravemother",
}


def test_the_display_commander_sets_seat_the_face_commander():
    """DSC, WOC and CMM: the commander a table gets is the one on the box."""
    seen = set()
    for path in sorted(PRECON_DIR.glob("*.json")):
        data = json.loads(path.read_text())
        if data.get("set") not in ("DSC", "WOC", "CMM"):
            continue
        assert data["name"] in FACE_COMMANDERS, f"{path.name}: a deck of these sets with no face commander on record"
        assert _sb_commanders(data["cards"]) == [FACE_COMMANDERS[data["name"]]], path.name
        seen.add(data["name"])
    assert seen == set(FACE_COMMANDERS)


def test_the_registry_lists_with_commanders_and_colours():
    rows = PreconStore().list()
    assert all(r["commander"] and r["card_count"] == 100 for r in rows)
    assert rows[0]["released"] >= rows[-1]["released"]


# ---- precon_sync: MTGJSON entries to .dck lines ----


def test_engine_name_folds_and_takes_the_front_face():
    assert engine_name({"name": "Lórien Revealed", "layout": "normal"}) == "Lorien Revealed"
    assert (
        engine_name({"name": "Brazen Borrower // Petty Theft", "faceName": "Brazen Borrower", "layout": "adventure"})
        == "Brazen Borrower"
    )
    assert engine_name({"name": "Wear // Tear", "faceName": "Wear", "layout": "split"}) == "Wear // Tear"
    assert (
        engine_name(
            {
                "name": "Okaun, Eye of Chaos // Okaun, Eye of Chaos",
                "faceName": "Okaun, Eye of Chaos",
                "layout": "reversible_card",
            }
        )
        == "Okaun, Eye of Chaos"
    )


def test_deck_lines_merge_printings_and_put_commanders_in_the_sideboard():
    deck = {
        "mainBoard": [
            {"name": "Sol Ring", "setCode": "LCC", "number": "300", "count": 1, "layout": "normal"},
            {"name": "Sol Ring", "setCode": "LCC", "number": "300", "count": 1, "layout": "normal", "isFoil": True},
            {"name": "Plains", "setCode": "LCC", "number": "350", "count": 5, "layout": "normal"},
            {"name": "Plains", "setCode": "LCC", "number": "351", "count": 4, "layout": "normal"},
            {
                "name": "Nezumi Graverobber // Nighteyes the Desecrator",
                "faceName": "Nighteyes the Desecrator",
                "setCode": "CMD",
                "number": "92",
                "count": 1,
                "layout": "flip",
                "side": "b",
            },
        ],
        "commander": [
            {"name": "Pantlaza, Sun-Favored", "setCode": "LCC", "number": "4", "count": 1, "layout": "normal"}
        ],
    }
    assert deck_lines(deck) == [
        "2 [LCC:300] Sol Ring",
        "5 [LCC:350] Plains",
        "4 [LCC:351] Plains",
        "SB: 1 [LCC:4] Pantlaza, Sun-Favored",
    ]


def test_problems_names_what_keeps_a_list_out():
    class Index:
        def get(self, name):
            return {"name": name} if name != "Nope" else None

    engine = frozenset({"Sol Ring", "Plains", "Pantlaza, Sun-Favored"})
    ok = ["1 [A:1] Sol Ring", "98 [A:2] Plains", "SB: 1 [A:3] Pantlaza, Sun-Favored"]
    assert problems(ok, Index(), engine) == []
    assert problems(ok[:2], Index(), engine) == ["99 cards", "no commander"]
    assert problems(
        ["1 [A:1] Nope", "1 [A:1] Ichor Elixir", "97 [A:2] Plains", "SB: 1 [A:3] Pantlaza, Sun-Favored"],
        Index(),
        engine,
    ) == [
        "unknown: Nope",
        "not in the engine: Ichor Elixir",
    ]


def test_slugify():
    assert slugify("Everyone's Invited!") == "everyones-invited"
    assert slugify("Counter Blitz (FINAL FANTASY X)") == "counter-blitz-final-fantasy-x"
    assert slugify("Heads I Win, Tails You Lose") == "heads-i-win-tails-you-lose"


def test_reviewed_plan_rides_on_the_record_while_the_list_matches(tmp_path):
    cards = ["99 [X:1] Island", "SB: 1 [X:2] Derevi, Empyrial Tactician"]
    _write(tmp_path, "d", "Derevi", cards)
    plans = tmp_path / "plans"
    plans.mkdir()
    (plans / "d.md").write_text("## Deck identity\nplan\n")
    (plans / "d.json").write_text(json.dumps({"gameplan_hash": decklist_hash(entries_from_dck(cards))}))
    store = PreconStore(tmp_path, plans)
    rec = store.get("d")
    assert rec["gameplan"] == "## Deck identity\nplan\n" and rec["gameplan_hash"] == decklist_hash(
        entries_from_dck(cards)
    )
    # A list edited since the review: no plan, so the seat generates one as before.
    _write(tmp_path, "d", "Derevi", ["98 [X:1] Island", "1 [X:3] Wonder", "SB: 1 [X:2] Derevi, Empyrial Tactician"])
    assert "gameplan" not in store.get("d")
    assert "gameplan" not in PreconStore(tmp_path, tmp_path / "none").get("d")


def test_every_bundled_precon_has_its_reviewed_plan():
    store = PreconStore()
    stale = []
    for pid in store.ids():
        rec = store.get(pid)
        if "gameplan" not in rec:
            stale.append(pid)
            continue
        assert not validate_plan(rec["gameplan"]), pid
        assert len(rec["gameplan"]) < MAX_PLAN_CHARS, pid
    assert not stale, f"no reviewed gameplan, or one reviewed against another list: {stale}"
    orphans = {p.stem for p in PLAN_DIR.glob("*.md")} - set(store.ids())
    assert not orphans, f"gameplans for precons that no longer exist: {orphans}"
