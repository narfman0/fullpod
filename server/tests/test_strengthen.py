"""Make this deck stronger (docs/deck-strengthen.md): advice, never a
generated deck. Every `in` shown was validated against the card index, the
colour identity, the deck and the engine; the route is the owner's deck only,
plan- and budget-gated, cached by (list, bracket, goal), one at a time."""

import json

import pytest
from helpers import FakeProvider, make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import llm, strengthen
from fullpod_server.auth import UserStore
from fullpod_server.brackets import estimate_bracket
from fullpod_server.card_data import CardIndex
from fullpod_server.decks import Deck, DeckCard
from fullpod_server.storage import open_store
from fullpod_server.usage import ledger

REPORT = {
    "assessment": "Your deck wants to recur creatures but only runs four ways to do it.",
    "target_bracket": 2,
    "swaps": [
        {"out": "Filler 1", "in": "Rampant Growth", "why": "You have eight lands too few."},
        {"out": "Filler 2", "in": "Rhystic Study", "why": "Blue, and not your colours."},
        {"out": "Filler 3", "in": "Demonic Tutor", "why": "A game changer above your bracket."},
        {"out": "Filler 4", "in": "Not A Real Card", "why": "Invented."},
        {"out": "Filler 5", "in": "Sol Ring", "why": "Already in the deck."},
        {"out": "Nothing Here", "in": "Filler 40", "why": "Out isn't in the deck."},
        {"out": "Filler 6", "in": "Unimplemented Card", "why": "The engine can't load it."},
        {"out": "Filler 7", "in": "Rampant Growth", "why": "The same card twice."},
    ],
    "keep": ["Sol Ring", "Nothing Here"],
    "warnings": ["Your curve tops out at five with no ramp past three."],
}


def _card(name, type_line, ci, rank, *, cost="{1}", text="", gc=False, legal="legal"):
    return {
        "oracle_id": f"o-{name}",
        "name": name,
        "layout": "normal",
        "cmc": 1,
        "type_line": type_line,
        "oracle_text": text,
        "mana_cost": cost,
        "color_identity": ci,
        "edhrec_rank": rank,
        "game_changer": gc,
        "legalities": {"commander": legal},
        "image_uris": {"normal": "img"},
        "set": "tst",
        "collector_number": str(rank),
    }


def _cards():
    cards = [
        _card("Meren of Clan Nel Toth", "Legendary Creature — Human Shaman", ["B", "G"], 50, cost="{2}{B}{G}"),
        _card("Sol Ring", "Artifact", [], 1, text="{T}: Add {C}{C}."),
        _card("Rhystic Study", "Enchantment", ["U"], 6, cost="{2}{U}", gc=True),
        _card("Demonic Tutor", "Sorcery", ["B"], 5, cost="{1}{B}", text="Search your library for a card.", gc=True),
        _card(
            "Rampant Growth",
            "Sorcery",
            ["G"],
            30,
            cost="{1}{G}",
            text="Search your library for a basic land card, put it onto the battlefield tapped, then shuffle.",
        ),
        # In the index, legal, in identity — but not in the engine's set files
        # (tests/data/mage-root), so it must never be suggested.
        _card("Unimplemented Card", "Sorcery", ["B"], 70, cost="{2}{B}"),
        _card("Swamp", "Basic Land — Swamp", ["B"], 9999, cost=""),
        _card("Kozilek, Butcher of Truth", "Legendary Creature — Eldrazi", [], 40, cost="{10}"),
    ]
    for i in range(60):
        cards.append(_card(f"Filler {i}", "Creature — Beast", [["B", "G"][i % 2]], 100 + i))
    return cards


@pytest.fixture
def index(tmp_path):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in _cards()) + "\n")
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=oracle)
    idx.build()
    return idx


@pytest.fixture
def engine_cards(monkeypatch):
    """The engine knows every card in the fixture index except one."""
    names = frozenset({c["name"] for c in _cards()} - {"Unimplemented Card"})
    monkeypatch.setattr(strengthen, "implemented_cards", lambda: names)
    return names


def _deck() -> Deck:
    return Deck(
        name="Meren grind",
        deck_id="d1",
        commanders=[DeckCard("Meren of Clan Nel Toth", 1)],
        mainboard=[DeckCard("Sol Ring", 1), *[DeckCard(f"Filler {i}", 1) for i in range(20)], DeckCard("Swamp", 30)],
    )


def _store(tmp_path):
    return open_store(f"sqlite:///{tmp_path / 's.sqlite3'}")


def test_every_in_is_validated_before_it_is_shown(index, engine_cards):
    """The model proposes eight swaps; exactly one survives, and each drop says
    why. Nothing reaches the player on the model's word alone."""
    swaps, dropped = strengthen.check_swaps(REPORT, _deck(), index, bracket=2)
    assert [(s["out"], s["in"]) for s in swaps] == [("Filler 1", "Rampant Growth")]
    assert dropped == [
        "Skipped Filler 2 → Rhystic Study: outside the commander's colour identity.",
        "Skipped Filler 3 → Demonic Tutor: above bracket 2.",
        "Skipped Filler 4 → Not A Real Card: no card by that name.",
        "Skipped Filler 5 → Sol Ring: already in the deck.",
        "Skipped “Nothing Here” → “Filler 40”: that card isn't in this deck.",
        "Skipped Filler 6 → Unimplemented Card: not in the game engine yet.",
    ]
    # A game changer is fine once the target bracket allows it.
    at_three, _ = strengthen.check_swaps(REPORT, _deck(), index, bracket=3)
    assert ("Filler 3", "Demonic Tutor") in [(s["out"], s["in"]) for s in at_three]


def test_a_colourless_commander_still_rules_out_coloured_cards(index, engine_cards):
    """An empty colour identity is not "no identity": under Kozilek a blue card
    is as far outside the deck as it would be under mono-green. The check is
    skipped only when there is no commander the index knows."""
    kozilek = Deck(
        name="Kozilek stompy",
        deck_id="d2",
        commanders=[DeckCard("Kozilek, Butcher of Truth", 1)],
        mainboard=[DeckCard(f"Filler {i}", 1) for i in range(20)],
    )
    data = {
        "swaps": [
            {"out": "Filler 1", "in": "Rhystic Study", "why": "Blue, and Kozilek has no colours."},
            {"out": "Filler 2", "in": "Sol Ring", "why": "Colourless: anyone can run it."},
        ]
    }
    swaps, dropped = strengthen.check_swaps(data, kozilek, index, bracket=3)
    assert [(s["out"], s["in"]) for s in swaps] == [("Filler 2", "Sol Ring")]
    assert dropped == ["Skipped Filler 1 → Rhystic Study: outside the commander's colour identity."]
    assert (
        "Colour identity: colourless"
        in strengthen.build_prompt(
            kozilek, index, bracket=3, goal="", estimate=estimate_bracket(strengthen.entries_of(kozilek), index.get)
        )[1]
    )


def test_swaps_are_capped(index, engine_cards):
    many = {"swaps": [{"out": f"Filler {i}", "in": f"Filler {40 + i}", "why": ""} for i in range(20)]}
    swaps, _ = strengthen.check_swaps(many, _deck(), index, bracket=2)
    assert len(swaps) == strengthen.MAX_SWAPS


def test_strengthen_deck_calls_the_draft_tier_and_caches(tmp_path, index, engine_cards):
    """One `draft`-tier call (Opus: "Haiku shouldn't build decks"), the deck
    itself untouched, the report kept and free to re-open."""
    fake = FakeProvider([REPORT])
    store = _store(tmp_path)
    deck = _deck()
    doc = strengthen.strengthen_deck(
        deck, index, bracket=2, goal="  more   interaction ", provider=fake, user="alice", store=store
    )
    call = fake.calls[0]
    assert call["tier"] == "draft" and call["tool"] is strengthen.TOOL
    assert "# The decklist with oracle text" in call["user"] and "more interaction" in call["user"]
    assert "Target bracket: 2 (Core)" in call["user"]
    assert doc["cached"] is False and doc["model"] == "fake-draft" and doc["by"] == "alice"
    assert doc["goal"] == "more interaction"  # normalized, so it is a stable key
    assert [s["in"] for s in doc["swaps"]] == ["Rampant Growth"]
    assert doc["warnings"][0].startswith("Your curve") and len(doc["warnings"]) == 7
    assert doc["keep"] == ["Sol Ring"]  # a name this deck doesn't have is not a keep
    assert [dc.name for dc in deck.mainboard][:2] == ["Sol Ring", "Filler 0"]  # advice: the deck is not edited

    again = strengthen.strengthen_deck(deck, index, bracket=2, goal="more interaction", provider=fake, store=store)
    assert again["cached"] is True and len(fake.calls) == 1
    # Another goal, another bracket, or one card changed: another report.
    strengthen.strengthen_deck(deck, index, bracket=2, goal="faster", provider=FakeProvider([REPORT]), store=store)
    deck.mainboard.append(DeckCard("Rampant Growth", 1))
    fresh = strengthen.strengthen_deck(deck, index, bracket=2, goal="more interaction", provider=fake, store=store)
    assert fresh["cached"] is False and len(fake.calls) == 2
    assert len(store.list(strengthen.STRENGTHEN_COLLECTION)) == 3
    # Re-opening the sheet asks about the list, not the ask: the newest report
    # about the deck as it now stands, and none of the three about the old one.
    latest = strengthen.latest_for("d1", strengthen.entries_of(deck), store)
    assert latest["key"] == fresh["key"] and latest["cached"] is True
    deck.mainboard.append(DeckCard("Filler 30", 1))
    assert strengthen.latest_for("d1", strengthen.entries_of(deck), store) is None


def test_the_gameplan_is_the_intent_when_one_is_cached(tmp_path, index, engine_cards):
    store = _store(tmp_path)
    deck = _deck()
    entries = strengthen.entries_of(deck)
    store.put("gameplans", strengthen.gameplan_hash(entries), {"plan": "## Win conditions\nRecur Meren."})
    fake = FakeProvider([REPORT])
    strengthen.strengthen_deck(deck, index, bracket=2, provider=fake, store=store)
    assert "Recur Meren." in fake.calls[0]["user"]


def test_the_players_own_gameplan_is_the_intent_over_a_cached_one(tmp_path, index, engine_cards):
    """A plan the player wrote onto the deck (docs/decks.md "Gameplan") is
    their word on what it means to do; it beats the generated one in the cache."""
    store = _store(tmp_path)
    deck = _deck()
    deck.gameplan = "## Win conditions\nGo wide and swing."
    store.put(
        "gameplans", strengthen.gameplan_hash(strengthen.entries_of(deck)), {"plan": "## Win conditions\nRecur Meren."}
    )
    fake = FakeProvider([REPORT])
    strengthen.strengthen_deck(deck, index, bracket=2, provider=fake, store=store)
    assert "Go wide and swing." in fake.calls[0]["user"] and "Recur Meren." not in fake.calls[0]["user"]


def test_one_pass_per_deck_at_a_time():
    with strengthen.only_one("d1"):
        with pytest.raises(strengthen.Busy), strengthen.only_one("d1"):
            pass
        with strengthen.only_one("d2"):  # another deck is fine
            pass
    with strengthen.only_one("d1"):  # released
        pass


@pytest.fixture
def app_env(tmp_path, monkeypatch, index, engine_cards):
    # The app's own index is the fixture one (`build_services` calls
    # `CardIndex()`), so the routes see the same small card pool.
    monkeypatch.setattr("fullpod_server.app.CardIndex", lambda: index)
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'strengthen.sqlite3'}")
    monkeypatch.setenv("FULLPOD_IMPORT_DECKS", str(tmp_path / "none"))
    fake = FakeProvider([REPORT, REPORT])
    monkeypatch.setattr(llm, "_all", lambda: [fake])
    return fake


def test_strengthen_route_gates_and_caches(app_env):
    fake = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        users = UserStore()
        alice = users.upsert_by_email("alice@example.com")["user_id"]
        users.set_plan(alice, "pro")
        users.upsert_by_email("bob@example.com")

        sign_in(c, "alice@example.com")
        paste = "1 Sol Ring\n1 Filler 1\n1 Filler 2\n\n1 Meren of Clan Nel Toth"
        deck_id = c.post("/api/decks", json={"paste": paste}).json()["deck_id"]
        # Nothing cached: the GET never generates and never spends.
        assert c.get(f"/api/decks/{deck_id}/strengthen").status_code == 404
        assert fake.calls == []
        # Someone else's deck is not theirs to read or spend on.
        sign_in(c, "bob@example.com")
        assert c.post(f"/api/decks/{deck_id}/strengthen", json={}).status_code == 404
        # A free plan: the plan gate, before any call.
        own = c.post("/api/decks", json={"paste": "1 Sol Ring\n\n1 Meren of Clan Nel Toth"}).json()["deck_id"]
        assert c.post(f"/api/decks/{own}/strengthen", json={}).status_code == 403
        assert fake.calls == []

        sign_in(c, "alice@example.com")
        r = c.post(f"/api/decks/{deck_id}/strengthen", json={"goal": "more interaction"})
        assert r.status_code == 200, r.text
        doc = r.json()
        assert doc["cached"] is False and doc["assessment"].startswith("Your deck wants")
        assert [(w["out"], w["in"]) for w in doc["swaps"]] == [("Filler 1", "Rampant Growth")]
        assert doc["bracket"] == 1 and doc["goal"] == "more interaction"  # the estimator's bracket by default
        assert len(fake.calls) == 1
        # Re-opening is free whatever was asked: the GET matches on the list.
        assert c.get(f"/api/decks/{deck_id}/strengthen").json()["goal"] == "more interaction"
        assert c.post(f"/api/decks/{deck_id}/strengthen", json={"goal": "more interaction"}).json()["cached"] is True
        assert len(fake.calls) == 1
        # The ledger knows what it cost and what it was for.
        assert ledger().summary()["by_kind"].get("strengthen") is not None  # the owner's /api/usage
        # A bracket the framework doesn't have.
        assert c.post(f"/api/decks/{deck_id}/strengthen", json={"bracket": 9}).status_code == 400
        # Editing the deck invalidates: the key is the list.
        c.post("/api/decks", json={"deck_id": deck_id, "paste": "1 Sol Ring\n\n1 Meren of Clan Nel Toth"})
        assert c.get(f"/api/decks/{deck_id}/strengthen").status_code == 404


def test_the_budget_gate_holds_before_the_call(app_env, monkeypatch):
    """A paid plan is not a balance: an account that cannot cover the pass is
    refused with what it would have cost, and nothing is asked of the model."""
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "0")  # no allowance: only what the owner grants
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "0")
    fake = app_env
    with TestClient(make_app()) as c:
        sign_in(c)  # the owner exists, and is not the one asking
        skint = UserStore().upsert_by_email("skint@example.com")["user_id"]
        UserStore().set_plan(skint, "pro")
        sign_in(c, "skint@example.com")
        deck_id = c.post("/api/decks", json={"paste": "1 Sol Ring\n\n1 Meren of Clan Nel Toth"}).json()["deck_id"]
        r = c.post(f"/api/decks/{deck_id}/strengthen", json={})
        assert r.status_code == 402 and "$0.30" in r.json()["detail"]
        assert fake.calls == []
