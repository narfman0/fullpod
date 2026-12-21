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
from fullpod_server.gameplan import (
    GAMEPLAN_VERSION,
    PLAN_COLLECTION,
    SECTIONS,
    deck_hash,
    decklist_hash,
    entries_from_dck,
)
from fullpod_server.golden_decks import GOLDEN_DIR, GoldenDeckStore, as_record, check, problems, slug_ok
from fullpod_server.mats import dck_commanders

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
        deck_hash(entries_from_dck(CARDS), dck_commanders("\n".join(CARDS))),
        {"version": GAMEPLAN_VERSION, "hash": "h", "plan": PLAN},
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


def test_a_moxfield_txt_export_becomes_a_candidate(tmp_path, index):
    """The documented hand workflow (docs/golden-decks.md "Moxfield"): export
    the deck as .txt, point `--from` at it. The printings in the export survive
    into the `.dck` lines the engine is given, and the commander lands on SB:."""
    source = tmp_path / "grinders.txt"
    source.write_text(
        "Commander\n1 Meren of Clan Nel Toth (TST) 50\n\n"
        "Deck\n1 Sol Ring (TST) 1\n49 Swamp (TST) 9\n49 Forest (TST) 10\n"
    )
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
    assert slug == "grinders"
    assert sorted(rec["cards"]) == sorted(CARDS)
    assert problems(rec, index, None) == []


async def test_a_seat_that_carries_a_plan_never_generates_one(tmp_path, index, monkeypatch):
    """The driver side of the same promise, on a fresh game and on a resume:
    a deck that arrives with a plan is played with that plan, and no model is
    called to make another (`xmage_game._prepare_gameplan`)."""
    from fullpod_server import xmage_game as xg
    from fullpod_server.decisions import DecisionRouter
    from fullpod_server.events import EventStream
    from fullpod_server.seats import AISeat

    generated: list[str] = []
    monkeypatch.setattr(xg, "get_or_generate", lambda name, *a, **k: generated.append(name))
    game_dir = tmp_path / "g-abc123"
    game_dir.mkdir()
    stream = EventStream(jsonl_path=game_dir / "events.jsonl")
    game = xg.XMageGame(stream, DecisionRouter(stream=stream), game_dir, card_index=index)
    dck = game_dir / "ai1.dck"
    dck.write_text("\n".join(CARDS) + "\n")
    seat = AISeat(
        seat="AI-1",
        user="AI1-x",
        deck={"name": "Graveyard Grinders", "cards": list(CARDS), "gameplan": PLAN, "gameplan_hash": "h-golden"},
        dck=dck,
        label="Meren of Clan Nel Toth",
    )
    await game._prepare_gameplan(seat)

    assert generated == []
    events = [e for e in stream.snapshot() if e.type in ("ai.gameplan", "error")]
    assert [e.type for e in events] == ["ai.gameplan"]
    assert events[0].data["hash"] == "h-golden" and events[0].data["cached"] is True
    assert events[0].data["plan"] == PLAN
    assert PLAN in seat.prompt_path.read_text()


async def test_a_seat_without_a_plan_has_one_written_for_its_commander(tmp_path, index, monkeypatch):
    """The miss path (#98): the seat's deck names its commander on its `SB:`
    line, and the plan's author is told so, with the index's whole cards."""
    from fullpod_server import xmage_game as xg
    from fullpod_server.decisions import DecisionRouter
    from fullpod_server.events import EventStream
    from fullpod_server.seats import AISeat

    asked: list[tuple] = []

    def fake(name, entries, lookup, **kw):
        asked.append((name, lookup, kw))
        return {"plan": PLAN, "hash": "h", "cached": False}

    monkeypatch.setattr(xg, "get_or_generate", fake)
    game_dir = tmp_path / "g-abc124"
    game_dir.mkdir()
    stream = EventStream(jsonl_path=game_dir / "events.jsonl")
    game = xg.XMageGame(stream, DecisionRouter(stream=stream), game_dir, card_index=index, owner="u-tester")
    dck = game_dir / "ai1.dck"
    dck.write_text("\n".join(CARDS) + "\n")
    seat = AISeat(seat="AI-1", user="AI1-x", deck={"name": "Someone's", "cards": list(CARDS)}, dck=dck, label="Meren")
    await game._prepare_gameplan(seat)

    # The call is the game owner's, under the game's reservation (#125).
    assert [(name, kw) for name, _, kw in asked] == [
        ("Someone's", {"commanders": ["Meren of Clan Nel Toth"], "account": "u-tester", "game_id": "g-abc124"})
    ]
    assert asked[0][1] == index.whole


async def test_a_failed_plan_says_so_without_the_providers_words(tmp_path, index, monkeypatch):
    """The stream is public (a public game's watchers, a shared replay): a
    plan the provider refused is announced in a fixed sentence, and what the
    provider said stays in the server log (#125)."""
    from fullpod_server import xmage_game as xg
    from fullpod_server.decisions import DecisionRouter
    from fullpod_server.events import EventStream
    from fullpod_server.seats import AISeat

    def refused(*a, **k):
        raise RuntimeError("401 key sk-or-secret for org org-secret is over its limit")

    monkeypatch.setattr(xg, "get_or_generate", refused)
    game_dir = tmp_path / "g-abc125"
    game_dir.mkdir()
    stream = EventStream(jsonl_path=game_dir / "events.jsonl")
    game = xg.XMageGame(stream, DecisionRouter(stream=stream), game_dir, card_index=index)
    dck = game_dir / "ai1.dck"
    dck.write_text("\n".join(CARDS) + "\n")
    seat = AISeat(seat="AI-1", user="AI1-x", deck={"name": "Someone's", "cards": list(CARDS)}, dck=dck, label="Meren")
    await game._prepare_gameplan(seat)

    errors = [e.data["message"] for e in stream.snapshot() if e.type == "error"]
    assert errors == ["Meren: gameplan unavailable; the AI plays without one"]
    assert "secret" not in (game_dir / "events.jsonl").read_text()
    assert seat.prompt_path is None


def test_a_draft_whose_name_is_taken_lands_beside_the_committed_deck(tmp_path, monkeypatch, index):
    """A draft is paid for once — Opus, and the plan cache doesn't hold it — so
    a name collision never throws it away: it is written next to the committed
    deck for the author to diff, and the registry does not serve it. A name
    given up front still settles the file before anything is drafted."""
    monkeypatch.setattr(deck_gen, "CardIndex", lambda *a, **k: index)
    monkeypatch.setattr(index, "build", lambda *a, **k: None)
    monkeypatch.setattr(deck_gen.llm, "require", lambda *a, **k: None)
    monkeypatch.setattr(deck_gen, "golden_candidate", lambda *a, **k: ("graveyard-grinders", record()))
    out = tmp_path / "golden"
    args = ["--commander", "Meren of Clan Nel Toth", "--bracket", "2", "--dir", str(out)]

    assert deck_gen.main(args) == 0 and (out / "graveyard-grinders.json").exists()
    assert deck_gen.main(args) == 0 and (out / "graveyard-grinders.candidate.json").exists()
    assert deck_gen.main(args) == 0 and (out / "graveyard-grinders.candidate-2.json").exists()
    with pytest.raises(SystemExit, match="reviewed change"):
        deck_gen.main([*args, "--name", "Graveyard Grinders"])
    # The drafts beside it are files, not decks: one record is served, and
    # `--check` names the rest as work in progress rather than as drift.
    assert [r["deck_id"] for r in GoldenDeckStore(out).list(index.get)] == ["graveyard-grinders"]
    report = io.StringIO()
    assert check(out, index, None, report) == 0
    assert report.getvalue().count("an unreviewed draft") == 2


# ---- review: notes, a swap with the plan to match, the hash recomputed ------

NAMED = PLAN + "\nRamp with Sol Ring early."


def test_a_review_swaps_a_card_and_the_plan_names_the_new_one(index):
    """The review a golden deck gets before it is committed (docs/golden-decks.md
    "What is in it"): the line keeps its count, takes the index's printing, the
    plan is edited to match, and the hash is the new list's."""
    data = record(gameplan=NAMED)
    out, said = deck_gen.review(
        data,
        index,
        notes="Grindy. Swapped Sol Ring for Filler 1: a pilot taps it badly.",
        swaps=[("Sol Ring", "Filler 1")],
        plan_replace=[("Sol Ring", "Filler 1")],
    )
    assert out["cards"][0].startswith("1 [") and out["cards"][0].endswith("] Filler 1")
    assert out["cards"][1:] == CARDS[1:] and "Filler 1 early" in out["gameplan"]
    assert out["gameplan_hash"] == decklist_hash(entries_from_dck(out["cards"])) != data["gameplan_hash"]
    assert out["notes"].startswith("Grindy. Swapped") and data["cards"] == CARDS  # the input is untouched
    assert said[0] == "swapped Sol Ring -> Filler 1" and said[1] == "plan: 'Sol Ring' -> 'Filler 1' (1x)"
    assert problems(out, index, None) == []
    # The plan never named it: the swap keeps the plan as it is.
    out, _ = deck_gen.review(record(), index, notes="Swapped.", swaps=[("Sol Ring", "Filler 1")])
    assert out["gameplan"] == PLAN and problems(out) == []


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"swaps": [("Sol Ring", "Filler 1")]}, "the plan still names Sol Ring"),
        ({"swaps": [("Mana Crypt", "Filler 1")]}, "'Mana Crypt' is not in the list"),
        ({"swaps": [("Sol Ring", "No Such Card")]}, "not a card the index knows"),
        ({"swaps": [("Sol Ring", "Meren of Clan Nel Toth")]}, "already in the list"),
        ({"plan_replace": [("Mana Crypt", "x")]}, "the plan does not say 'Mana Crypt'"),
    ],
)
def test_a_review_that_would_leave_the_record_lying_is_refused(index, kw, why):
    with pytest.raises(deck_gen.ReviewRefused, match=why):
        deck_gen.review(record(gameplan=NAMED), index, notes="n", **kw)
    with pytest.raises(deck_gen.ReviewRefused, match="written in the notes"):
        deck_gen.review(record(), index, swaps=[("Sol Ring", "Filler 1")])


def test_the_review_cli_edits_in_place_and_says_what_problems_reports(tmp_path, monkeypatch, capsys, index):
    monkeypatch.setattr(deck_gen, "CardIndex", lambda *a, **k: index)
    monkeypatch.setattr(index, "build", lambda *a, **k: None)
    monkeypatch.setattr(deck_gen, "implemented_cards", lambda: None)
    out = tmp_path / "golden"
    out.mkdir()
    write(out, gameplan=NAMED)
    path = out / "graveyard-grinders.json"
    before = path.read_text()
    base = ["review", "graveyard-grinders", "--dir", str(out), "--notes", "Swapped Sol Ring for Filler 1."]

    assert deck_gen.main([*base, "--swap", "Sol Ring=Filler 1"]) == 2  # the plan still names it
    assert path.read_text() == before and "refused: the plan still names Sol Ring" in capsys.readouterr().err

    assert deck_gen.main([*base, "--swap", "Sol Ring=Filler 1", "--plan-replace", "Sol Ring=Filler 1"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"reviewed {path}" and lines[1] == "  swapped Sol Ring -> Filler 1"
    assert lines[-1] == "  problems(): none — commit it"
    data = json.loads(path.read_text())
    assert data["notes"] == "Swapped Sol Ring for Filler 1." and problems(data, index, None) == []

    # What problems() says is printed and is the exit code: a review can leave work to do.
    tutor = ["--swap", "Filler 1=Demonic Tutor", "--plan-replace", "Filler 1=Demonic Tutor", "--notes", "Tutor in."]
    assert deck_gen.main(["review", "graveyard-grinders", "--dir", str(out), *tutor]) == 1
    assert "  needs work: " in capsys.readouterr().out
    with pytest.raises(SystemExit):
        deck_gen.main(["review", "graveyard-grinders", "--dir", str(out)])  # nothing to review
    with pytest.raises(SystemExit):
        deck_gen.main(["review", "no-such-deck", "--dir", str(out), "--notes", "x"])
