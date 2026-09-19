"""The golden deck registry (`server/data/golden`): what a committed record
must be, what the store serves a seat, and the authoring CLI that writes
candidates for review (docs/golden-decks.md). No model is called: the draft
and the plan are stubs, as they are for every `deck_gen` test."""

import io
import json
import random

import pytest

from fullpod_server import deck_gen
from fullpod_server.card_data import CardIndex
from fullpod_server.gameplan import PLAN_COLLECTION, SECTIONS, deck_hash, decklist_hash, entries_from_dck
from fullpod_server.golden_decks import GOLDEN_DIR, GoldenDeckStore, as_record, check, problems, slug_ok

PLAN = "\n".join(f"## {s}\ntext" for s in SECTIONS)
STALE = "gameplan was reviewed against another list (hash is stale) — re-review it"
CARDS = [
    "1 [TST:1] Sol Ring",
    "49 [TST:9] Swamp",
    "49 [TST:10] Forest",
    "SB: 1 [TST:50] Meren of Clan Nel Toth",
]


def record(**over) -> dict:
    data = {
        "name": "Graveyard Grinders",
        "bracket": 2,
        "archetype": "aristocrats",
        "notes": "Grindy, low interaction, wins late.",
        "provenance": "deck_gen draft, reviewed by hand",
        "cards": list(CARDS),
        "gameplan": PLAN,
        "gameplan_hash": decklist_hash(entries_from_dck(CARDS)),
    }
    data.update(over)
    return data


def write(d, stem="graveyard-grinders", **over):
    (d / f"{stem}.json").write_text(json.dumps(record(**over)))
    return d


def _card(name, type_line, ci, rank, *, text="", gc=False):
    return {
        "oracle_id": f"o-{name}",
        "name": name,
        "layout": "normal",
        "cmc": 1,
        "type_line": type_line,
        "oracle_text": text,
        "mana_cost": "{1}",
        "color_identity": ci,
        "edhrec_rank": rank,
        "game_changer": gc,
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "img"},
        "set": "tst",
        "collector_number": str(rank),
    }


@pytest.fixture
def index(tmp_path):
    cards = [
        _card("Meren of Clan Nel Toth", "Legendary Creature — Human Shaman", ["B", "G"], 50),
        _card("Sol Ring", "Artifact", [], 1, text="{T}: Add {C}{C}."),
        _card("Swamp", "Basic Land — Swamp", ["B"], 9001),
        _card("Forest", "Basic Land — Forest", ["G"], 9002),
        _card("Demonic Tutor", "Sorcery", ["B"], 5, text="Search your library for a card.", gc=True),
        _card("Armageddon", "Sorcery", ["W"], 400, text="Destroy all lands."),
    ]
    # Enough B/G filler that a draft has a pool to pick 63 nonland from.
    cards += [_card(f"Filler {i}", "Creature — Beast", [["B", "G"][i % 2]], 100 + i) for i in range(90)]
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in cards) + "\n")
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=oracle)
    idx.build()
    return idx


# ---- the registry ----------------------------------------------------------


def test_a_record_is_the_list_and_the_plan_reviewed_against_it(tmp_path, index):
    """The store serves a golden deck in the same shape a generated deck has,
    so it reads, clones and seats everywhere one does — plus the plan."""
    store = GoldenDeckStore(write(tmp_path))
    rec = store.get("graveyard-grinders", index.get)
    assert rec["deck_id"] == "graveyard-grinders" and rec["golden"] is True
    assert rec["name"] == "Graveyard Grinders" and rec["bracket"] == 2
    assert rec["commander"] == "Meren of Clan Nel Toth" and rec["colors"] == "BG"
    assert sum(c["count"] for c in rec["cards"]) == 100
    assert rec["dck"].splitlines()[0] == "1 [TST:1] Sol Ring"
    assert rec["gameplan"] == PLAN and rec["gameplan_hash"]
    assert store.get("nope") is None and store.get("../../etc/passwd") is None
    assert not slug_ok("../x") and slug_ok("graveyard-grinders")


def test_the_listing_is_by_bracket_and_carries_no_decklist(tmp_path, index):
    write(tmp_path, "b", name="B deck", bracket=4)
    write(tmp_path, "a", name="A deck", bracket=2)
    rows = GoldenDeckStore(write(tmp_path, "c", name="C deck", bracket=2)).list(index.get)
    assert [r["deck_id"] for r in rows] == ["a", "c", "b"]
    assert all("cards" not in r and "dck" not in r and "gameplan" not in r for r in rows)
    assert all(r["golden"] for r in rows)


def test_random_for_bracket_only_offers_that_bracket(tmp_path, index):
    store = GoldenDeckStore(write(tmp_path, bracket=3))
    assert store.random_for_bracket(3, random.Random(0), index.get)["deck_id"] == "graveyard-grinders"
    assert store.random_for_bracket(4, random.Random(0)) is None
    assert GoldenDeckStore(tmp_path / "none").list() == []


def test_a_golden_deck_hands_its_plan_to_the_driver(tmp_path, index):
    """`as_engine_deck` is what the seat plays: the reviewed plan travels with
    the list, so the driver never generates one for a golden deck."""
    rec = GoldenDeckStore(write(tmp_path)).get("graveyard-grinders", index.get)
    deck = deck_gen.as_engine_deck(rec)
    assert deck["name"] == "Graveyard Grinders" and deck["ai_deck_id"] == "graveyard-grinders"
    assert deck["cards"][0] == "1 [TST:1] Sol Ring" and deck["gameplan"] == PLAN
    # A generated record has no plan of its own: the driver caches one as before.
    assert "gameplan" not in deck_gen.as_engine_deck({"name": "x", "dck": "1 [A:1] Sol Ring\n", "deck_id": "g"})


# ---- what CI holds every committed file to ---------------------------------


def test_problems_names_what_keeps_a_deck_out_without_card_data():
    assert problems(record()) == []
    assert problems(record(cards=CARDS[:2])) == ["50 cards", "no commander", STALE]
    assert problems(record(bracket=9)) == ["bracket 9 is not 1-5"]
    assert problems(record(notes="", provenance="")) == ["no notes", "no provenance"]
    assert problems(record(gameplan="## Deck identity\nonly one")) == [
        "gameplan is missing sections: " + ", ".join(SECTIONS[1:])
    ]
    assert problems(record(gameplan="", gameplan_hash="")) == ["no gameplan", "no gameplan_hash"]


def test_an_edited_list_invalidates_the_reviewed_plan():
    """The one check that makes the repo the source of truth: a list edited
    without the plan being read again describes a deck that no longer exists."""
    edited = record(cards=["2 [TST:1] Sol Ring", *CARDS[1:]])
    assert problems(edited) == ["101 cards", STALE]
    # The hash is the list alone: a new plan prompt version doesn't stale a review.
    entries = entries_from_dck(CARDS)
    assert decklist_hash(entries) != deck_hash(entries)


def test_problems_against_the_card_data(index):
    engine = frozenset({"Sol Ring", "Swamp", "Forest", "Meren of Clan Nel Toth", "Demonic Tutor", "Armageddon"})
    assert problems(record(), index, engine) == []
    unknown = record(cards=["1 [TST:1] Nope", "48 [TST:9] Swamp", *CARDS[2:]])
    assert "unknown: Nope" in problems(unknown, index, engine)
    thin = problems(record(), index, frozenset({"Swamp", "Forest"}))
    assert "not in the engine: Sol Ring, Meren of Clan Nel Toth" in thin
    # Drift upward: a bracket-2 deck that now reads as 4 is the rot to catch.
    drifted = record(cards=["1 [TST:1] Armageddon", "48 [TST:9] Swamp", *CARDS[2:]])
    assert any(p.startswith("estimates at bracket 4, not 2") for p in problems(drifted, index, engine))
    # Game changers over the bracket's budget, named.
    gc = record(bracket=1, cards=["1 [TST:5] Demonic Tutor", "48 [TST:9] Swamp", *CARDS[2:]])
    assert "1 game changers (bracket 1 allows 0): Demonic Tutor" in problems(gc, index, engine)


def test_check_reports_every_bad_file(tmp_path, index):
    write(tmp_path)
    write(tmp_path, "Bad Slug", bracket=None)
    out = io.StringIO()
    assert check(tmp_path, index, None, out) == 1
    text = out.getvalue()
    assert "Bad Slug.json" in text and "file name is not a slug" in text
    assert "1 of 2 golden decks have problems" in text


def test_every_committed_golden_deck_is_complete():
    """The registry's invariant, on every run: a 100-card Commander list, the
    provenance and notes a person reads, and a gameplan reviewed against this
    exact list. The card-by-card half (in the engine, the bracket it claims)
    needs the real card data and is `deck_gen --check`'s."""
    for path in sorted(GOLDEN_DIR.glob("*.json")):
        data = json.loads(path.read_text())
        assert problems(data) == [], f"{path.name}: {problems(data)}"
        assert slug_ok(path.stem), path.name
        assert as_record(path.stem, data)["commander"], path.name


# ---- the authoring CLI -----------------------------------------------------


def test_golden_candidate_drafts_a_record_for_review(tmp_path, index):
    """`deck_gen --commander X --bracket N`: one draft, one plan, a file a
    person edits. Nothing is persisted and nothing reaches a game — the
    candidate is a file, and review is what makes it a golden deck."""
    from fullpod_server.storage import SqliteStore

    def fake_draft(system, user):
        assert "Meren of Clan Nel Toth" in user and "bracket 2" in system
        return json.dumps(
            {"name": "Graveyard Grinders", "archetype": "aristocrats", "nonland": ["Sol Ring"], "lands": []}
        )

    slug, rec = deck_gen.golden_candidate(
        index,
        2,
        commander="Meren of Clan Nel Toth",
        rng=random.Random(0),
        generate=fake_draft,
        plan_generate=lambda s, u: PLAN,
        plan_store=SqliteStore(tmp_path / "plans.sqlite3"),
        engine_cards=False,
        notes="Grindy.",
    )
    assert slug == "graveyard-grinders" and rec["archetype"] == "aristocrats"
    assert sum(c for c, _ in entries_from_dck(rec["cards"])) == 100
    assert rec["gameplan"] == PLAN and rec["provenance"].startswith("deck_gen draft")
    assert problems(rec, index, None) == []


def test_golden_candidate_adopts_a_list_instead_of_drafting(tmp_path, index):
    """The Moxfield workflow's landing point (manual by design): a list
    exported by hand becomes a candidate, with a plan drafted against it."""
    source = tmp_path / "grinders.json"
    source.write_text(json.dumps({"name": "Graveyard Grinders", "cards": CARDS}))
    from fullpod_server.storage import SqliteStore

    slug, rec = deck_gen.golden_candidate(
        index,
        2,
        source=source,
        archetype="aristocrats",
        notes="Grindy.",
        provenance="Moxfield export, 2026-09-19",
        plan_generate=lambda s, u: PLAN,
        plan_store=SqliteStore(tmp_path / "plans.sqlite3"),
    )
    assert slug == "graveyard-grinders"
    assert rec["cards"] == CARDS and rec["gameplan"] == PLAN
    assert rec["provenance"] == "Moxfield export, 2026-09-19" and rec["bracket"] == 2
    assert problems(rec, index, None) == []


def test_the_cli_writes_a_candidate_and_never_overwrites_a_committed_one(tmp_path, monkeypatch, index):
    from fullpod_server.storage import default_store

    source = tmp_path / "grinders.json"
    source.write_text(json.dumps({"name": "Graveyard Grinders", "cards": CARDS}))
    # The plan comes from the cache, so the CLI makes no model call here.
    default_store().put(
        PLAN_COLLECTION,
        deck_hash(entries_from_dck(CARDS)),
        {"version": 3, "hash": deck_hash(entries_from_dck(CARDS)), "plan": PLAN},
    )
    monkeypatch.setattr(deck_gen, "CardIndex", lambda *a, **k: index)
    monkeypatch.setattr(index, "build", lambda *a, **k: None)
    out = tmp_path / "golden"
    args = [
        "--from",
        str(source),
        "--bracket",
        "2",
        "--provenance",
        "Moxfield export",
        "--archetype",
        "aristocrats",
        "--notes",
        "Grindy.",
        "--dir",
        str(out),
    ]
    assert deck_gen.main(args) == 0
    written = json.loads((out / "graveyard-grinders.json").read_text())
    assert problems(written) == [] and written["gameplan"] == PLAN
    with pytest.raises(SystemExit, match="reviewed change"):
        deck_gen.main(args)
    assert deck_gen.main([*args, "--force"]) == 0
    assert deck_gen.main(["--check", "--dir", str(out)]) == 0


def test_the_cli_insists_on_the_provenance_of_a_list_it_did_not_draft(tmp_path, monkeypatch, index):
    monkeypatch.setattr(deck_gen, "CardIndex", lambda *a, **k: index)
    monkeypatch.setattr(index, "build", lambda *a, **k: None)
    with pytest.raises(SystemExit):
        deck_gen.main(["--from", str(tmp_path / "x.json"), "--bracket", "2"])
    with pytest.raises(SystemExit):
        deck_gen.main(["--commander", "Meren of Clan Nel Toth"])  # no bracket
