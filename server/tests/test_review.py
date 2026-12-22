"""Game review (docs/game-review.md): the transcript shows the reviewed seat
its own questions (hand and all) and never another human's; the route is
participants-only, finished-only, plan- and budget-gated, cached."""

import json

import pytest
from helpers import FakeProvider, make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import llm, review
from fullpod_server.auth import UserStore
from fullpod_server.storage import open_store
from fullpod_server.usage import ledger

REVIEW = {
    "summary": "You lost on turn 6 to a wide board you could have wiped.",
    "turns": [
        {
            "turn": 3,
            "seq": 12,
            "did": "Cast Sol Ring",
            "better": "Play Mountain, cast Sol Ring, then Norin",
            "why": "Tempo.",
        },
        {"turn": 5, "seq": 9999, "did": "x", "better": "y", "why": "z"},
    ],
    "patterns": ["You never attacked with open mana.", ""],
    "deck_notes": "",
}


def _events(seat_people, *, finished=True):
    humans = list(seat_people)
    ev = [
        {
            "seq": 0,
            "ts": 1.0,
            "type": "game.created",
            "data": {
                "players": [*humans, "AI-1"],
                "seat_labels": {**{s: f"Person {s}" for s in humans}, "AI-1": "Rival"},
                "human_seats": humans,
                "seat_people": seat_people,
                "cpu_seats": ["AI-1"],
                "visibility": "public",
                "owner": next(iter(seat_people.values())),
            },
        },
        {"seq": 1, "ts": 1.0, "type": "seat.joined", "seat": "You", "data": {"deck": "Norin"}},
        {"seq": 2, "ts": 1.0, "type": "seat.joined", "seat": "AI-1", "data": {"deck": "Faceless Menace", "cpu": True}},
        {"seq": 3, "ts": 1.0, "type": "engine.message", "data": {"text": "— Turn 1 (You) —"}},
        {
            "seq": 4,
            "ts": 1.0,
            "type": "board.state",
            "seat": "You",
            "data": {
                "board": [
                    {"name": "You", "life": 40, "hand": [{"name": "Mountain"}] * 7, "battlefield": []},
                    {
                        "name": "Rival",
                        "life": 40,
                        "hand_size": 7,
                        "battlefield": [{"name": "Sol Ring", "tapped": True}],
                    },
                ]
            },
        },
        {
            "seq": 5,
            "ts": 1.0,
            "type": "decision.requested",
            "seat": "You",
            "data": {
                "kind": "confirm",
                "request_id": "r1",
                "message": "[T1] Mulligan? Your hand: Mountain, Norin the Wary, Big Score.",
                "options": [{"id": "yes", "label": "Mulligan"}, {"id": "no", "label": "Keep"}],
            },
        },
        {
            "seq": 6,
            "ts": 1.0,
            "type": "decision.taken",
            "seat": "You",
            "data": {"request_id": "r1", "choice": "no", "label": "Keep"},
        },
    ]
    if "P2" in humans:
        ev += [
            {
                "seq": 7,
                "ts": 1.0,
                "type": "decision.requested",
                "seat": "P2",
                "data": {
                    "kind": "confirm",
                    "request_id": "r2",
                    "message": "[T1] Mulligan? Your hand: Swamp, Damnation, Thoughtseize.",
                    "options": [{"id": "yes", "label": "Mulligan"}, {"id": "no", "label": "Keep"}],
                },
            },
            {
                "seq": 8,
                "ts": 1.0,
                "type": "decision.taken",
                "seat": "P2",
                "data": {"request_id": "r2", "choice": "no", "label": "Keep"},
            },
        ]
    ev += [
        {"seq": 10, "ts": 1.0, "type": "engine.message", "data": {"text": "— Turn 3 (You) —"}},
        {
            "seq": 11,
            "ts": 1.0,
            "type": "decision.requested",
            "seat": "You",
            "data": {
                "kind": "priority",
                "request_id": "r3",
                "message": "[T3 Main] Play spells and abilities",
                "options": [
                    {"id": "idx:0", "label": "Mountain (land)"},
                    {"id": "idx:1", "label": "Sol Ring (cast · {1})"},
                ],
            },
        },
        {
            "seq": 12,
            "ts": 1.0,
            "type": "decision.taken",
            "seat": "You",
            "data": {"request_id": "r3", "choice": "idx:1", "label": "Sol Ring (cast · {1})"},
        },
        {
            "seq": 13,
            "ts": 1.0,
            "type": "decision.taken",
            "seat": "AI-1",
            "data": {"request_id": "a1", "choice": "idx:0", "label": "Attack with everything", "rationale": "lethal"},
        },
        {"seq": 14, "ts": 1.0, "type": "engine.message", "data": {"text": "Rival did 40 combat damage to You."}},
    ]
    if finished:
        ev.append({"seq": 15, "ts": 2.0, "type": "game.finished", "data": {"result": "Rival wins", "winner": "Rival"}})
    return ev


def test_transcript_shows_own_hand_never_anothers():
    ev = _events({"You": "alice", "P2": "bob"})
    mine = review.build_transcript(ev, "You")
    assert "THE REVIEWED PLAYER" in mine.split("\n# The game")[0]
    assert "Norin the Wary, Big Score" in mine  # my own mulligan question, hand and all
    assert "[could: Mountain (land); Sol Ring (cast · {1})]" in mine  # what I could have cast
    assert "Damnation" not in mine and "Thoughtseize" not in mine  # P2's hand is not mine to see
    assert "#8 Person P2 → Keep" in mine  # but what P2 did is public
    assert "#13 Rival → Attack with everything" in mine
    assert (
        "[board] You 40 life, 7 in hand, battlefield: — | Rival 40 life, 7 in hand, battlefield: Sol Ring (T)" in mine
    )
    assert mine.count("[board]") == 1  # one per turn, from the reviewed seat's board
    assert "## Turn 1 (You)" in mine and "## Turn 3 (You)" in mine and "**Rival wins**" in mine

    theirs = review.build_transcript(ev, "P2")
    assert "Damnation" in theirs and "Norin the Wary, Big Score" not in theirs

    # the trimmed form drops the option lists first
    assert "[could:" not in review.build_transcript(ev, "You", with_options=False)


def _store(tmp_path):
    return open_store(f"sqlite:///{tmp_path / 'r.sqlite3'}")


def test_review_game_calls_the_review_tier_and_caches(tmp_path):
    ev = _events({"You": "alice"})
    fake = FakeProvider([REVIEW])
    store = _store(tmp_path)
    doc = review.review_game("g1", ev, "You", provider=fake, user="alice", store=store)
    assert fake.calls[0]["tier"] == "review" and fake.calls[0]["tool"] is review.TOOL
    assert fake.calls[0]["user"].startswith("# Players")
    assert doc["cached"] is False and doc["model"] == "fake-review" and doc["seat"] == "You" and doc["by"] == "alice"
    assert doc["summary"].startswith("You lost")
    assert doc["turns"][0]["seq"] == 12 and doc["turns"][1]["seq"] is None  # an unknown seq is dropped, the entry kept
    assert doc["patterns"] == ["You never attacked with open mana."]  # blanks dropped
    assert store.get("reviews", "g1:You:fake-review")["by"] == "alice"
    again = review.review_game("g1", ev, "You", provider=fake, store=store)
    assert again["cached"] is True and len(fake.calls) == 1
    assert review.cached_review("g1", "P2", "fake-review", store) is None
    assert [r["game_id"] for r in review.reviews_by("alice", store)] == ["g1"]
    assert review.reviews_by("bob", store) == []


def test_review_cache_is_per_model(tmp_path):
    """Switching the provider reviews the game again beside the first review,
    never over it — that pair is the bake-off (docs/game-review.md)."""
    ev = _events({"You": "alice"})
    store = _store(tmp_path)
    first = FakeProvider([REVIEW])
    review.review_game("g1", ev, "You", provider=first, user="alice", store=store)
    other = FakeProvider([REVIEW])
    other.defaults = {**other.defaults, "review": "deepseek/deepseek-v4-flash"}
    doc = review.review_game("g1", ev, "You", provider=other, user="alice", store=store)
    assert doc["cached"] is False and len(other.calls) == 1
    assert sorted(r["model"] for r in store.list("reviews")) == ["deepseek/deepseek-v4-flash", "fake-review"]
    assert review.review_game("g1", ev, "You", provider=first, store=store)["cached"] is True
    assert review.review_game("g1", ev, "You", provider=other, store=store)["cached"] is True
    assert len(first.calls) == len(other.calls) == 1
    assert len(review.reviews_by("alice", store)) == 2  # both are alice's — the pair the bake-off reads


def test_reviews_written_to_game_dirs_are_imported_once(tmp_path):
    """Reviews lived in the game dir for a day; a box with those files gets
    them into the store at boot, files kept, and a second boot does nothing."""
    games = tmp_path / "games"
    (games / "g1").mkdir(parents=True)
    legacy = {"version": review.REVIEW_VERSION, "model": "claude-sonnet-5", "seat": "You", "summary": "old"}
    (games / "g1" / "review-You.json").write_text(json.dumps(legacy))
    (games / "g1" / "review-You.deepseek-deepseek-v4-flash.json").write_text(
        json.dumps({**legacy, "model": "deepseek/deepseek-v4-flash", "summary": "cheap"})
    )
    store = _store(tmp_path)
    assert review.import_legacy_reviews(games, store) == 2
    assert review.cached_review("g1", "You", "claude-sonnet-5", store)["summary"] == "old"
    assert review.cached_review("g1", "You", "deepseek/deepseek-v4-flash", store)["summary"] == "cheap"
    assert review.cached_review("g1", "You", "claude-haiku-4-5", store) is None
    assert review.import_legacy_reviews(games, store) == 0
    assert (games / "g1" / "review-You.json").exists()


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'review.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    fake = FakeProvider([REVIEW, REVIEW])
    monkeypatch.setattr(llm, "_all", lambda: [fake])
    return tmp_path / "games", fake


def test_review_route_gates_and_caches(app_env):
    games, fake = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        users = UserStore()
        alice = users.upsert_by_email("alice@example.com")["user_id"]
        bob = users.upsert_by_email("bob@example.com")["user_id"]
        users.set_plan(alice, "pro")
        d = games / "g1"
        d.mkdir(parents=True)
        (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in _events({"You": alice, "P2": bob})))

        # a stranger who can read the public game still can't review it
        sign_in(c, "carol@example.com")
        assert c.get("/api/games/g1").status_code == 200
        assert c.post("/api/games/g1/review", json={}).status_code == 403
        # a free-plan participant: the plan gate
        sign_in(c, "bob@example.com")
        assert c.post("/api/games/g1/review", json={}).status_code == 403
        assert c.get("/api/games/g1/review").status_code == 404  # nothing cached, nothing spent
        # a pro participant: generated, charged, cached
        sign_in(c, "alice@example.com")
        r = c.post("/api/games/g1/review", json={})
        assert r.status_code == 200, r.text
        doc = r.json()
        assert doc["seat"] == "You" and doc["cached"] is False and doc["turns"][0]["seq"] == 12
        assert len(fake.calls) == 1
        assert c.get("/api/games/g1/review").json()["cached"] is True
        assert c.post("/api/games/g1/review", json={}).json()["cached"] is True
        assert len(fake.calls) == 1
        usage = ledger().summary()  # the owner's /api/usage
        assert usage["by_kind"].get("review") is not None
        # another seat is another review; a non-human seat is refused
        assert c.post("/api/games/g1/review", json={"seat": "AI-1"}).status_code == 400
        # force is the owner's: alice's is ignored (still cached)
        assert c.post("/api/games/g1/review", json={"force": True}).json()["cached"] is True
        assert len(fake.calls) == 1

        # the account keeps it: listed with the game's row, and still listed
        # (game: None) after the game's logs are deleted
        mine = c.get("/api/me/reviews").json()["reviews"]
        assert [m["review"]["game_id"] for m in mine] == ["g1"] and mine[0]["game"]["game_id"] == "g1"
        assert mine[0]["review"]["by"] == alice
        sign_in(c, "bob@example.com")
        assert c.get("/api/me/reviews").json()["reviews"] == []  # bob didn't pay for it
        sign_in(c, "alice@example.com")
        assert c.delete("/api/games/g1/history").json() == {"deleted": True}
        mine = c.get("/api/me/reviews").json()["reviews"]
        assert mine[0]["game"] is None and mine[0]["review"]["summary"].startswith("You lost")
        assert c.get("/api/games/g1/review").status_code == 404  # the game's own route needs the game

        # a running game: 409
        sign_in(c)
        live = c.post("/api/games", json={}).json()["game_id"]
        assert c.post(f"/api/games/{live}/review", json={}).status_code == 409


def test_a_stored_review_is_returned_without_reading_the_record(app_env, monkeypatch):
    """#132: POST /review with a stored review read the whole record
    (`load_events`) and scanned it on the loop, every time, with no charge
    or limit — the cached review needs neither."""
    from fullpod_server.routes import review as review_routes

    games, fake = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        users = UserStore()
        alice = users.upsert_by_email("alice@example.com")["user_id"]
        bob = users.upsert_by_email("bob@example.com")["user_id"]
        users.set_plan(alice, "pro")
        d = games / "g1"
        d.mkdir(parents=True)
        (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in _events({"You": alice, "P2": bob})))
        loads = {"n": 0}
        real = review_routes.load_events

        def counting(*a, **kw):
            loads["n"] += 1
            return real(*a, **kw)

        monkeypatch.setattr(review_routes, "load_events", counting)
        sign_in(c, "alice@example.com")
        assert c.post("/api/games/g1/review", json={}).json()["cached"] is False
        assert loads["n"] == 1
        for _ in range(20):
            assert c.post("/api/games/g1/review", json={}).json()["cached"] is True
        assert loads["n"] == 1 and len(fake.calls) == 1
