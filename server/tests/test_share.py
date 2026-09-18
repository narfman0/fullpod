"""Signed-out replay reads (docs/share-replays.md "Share links"): a public game's
`/api/share/games/{id}` (+ /events, /board) work with no session cookie at
all; a private one 404s the same way it does for a stranger's account."""

import json

import pytest
from helpers import make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server.auth import UserStore


def _game(data_dir, game_id, *, owner, seat_people, visibility="public"):
    d = data_dir / game_id
    d.mkdir(parents=True)
    events = [
        {
            "seq": 0,
            "ts": 100.0,
            "type": "game.created",
            "data": {
                "players": [*seat_people, "AI-1"],
                "seat_labels": {**{s: f"Person {s}" for s in seat_people}, "AI-1": "Rival"},
                "owner": owner,
                "seat_people": seat_people,
                "human_seats": list(seat_people),
                "visibility": visibility,
                "seed": 1,
            },
        },
        {"seq": 1, "ts": 101.0, "type": "engine.message", "data": {"text": "— Turn 1 (x) —"}},
        {
            "seq": 2,
            "ts": 102.0,
            "type": "board.state",
            "seat": "You",
            "data": {"board": [{"name": "x", "life": 40}]},
        },
        {"seq": 3, "ts": 200.0, "type": "game.finished", "data": {"result": "over", "winner": "x"}},
    ]
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'share.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    return tmp_path / "games"


def test_public_game_readable_with_no_cookie(app_env):
    games = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        alice = UserStore().upsert_by_email("alice@example.com")["user_id"]
        _game(games, "pub1", owner=alice, seat_people={"You": alice})
        c.cookies.clear()  # a friend with no account, or not signed in on this browser

        info = c.get("/api/share/games/pub1")
        assert info.status_code == 200
        assert info.json()["visibility"] == "public"
        assert info.json()["my_seat"] is None  # anonymous never has a seat

        events = c.get("/api/share/games/pub1/events?boards=0").json()["events"]
        assert [e["type"] for e in events] == ["game.created", "engine.message", "board.state", "game.finished"]
        assert "board" not in events[2]["data"] and events[2]["data"]["board_ref"] == 2

        board = c.get("/api/share/games/pub1/board?at=2").json()
        assert board["board"] == [{"name": "x", "life": 40}]

        # the authenticated route still needs a cookie — the middleware gates
        # /api/games/*; only /api/share/* is exempt
        assert c.get("/api/games/pub1").status_code == 401


def test_private_game_is_404_without_an_account(app_env):
    games = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        alice = UserStore().upsert_by_email("alice@example.com")["user_id"]
        _game(games, "priv1", owner=alice, seat_people={"You": alice}, visibility="private")
        c.cookies.clear()

        assert c.get("/api/share/games/priv1").status_code == 404
        assert c.get("/api/share/games/priv1/events").status_code == 404
        assert c.get("/api/share/games/priv1/board?at=2").status_code == 404
        # and the authenticated route, with no cookie at all, is a plain 401 —
        # the sign-in middleware still gates everything else
        assert c.get("/api/games/priv1").status_code == 401


def test_unknown_game_is_404_not_500(app_env):
    with TestClient(make_app()) as c:
        assert c.get("/api/share/games/nope1234abcd").status_code == 404


def test_card_by_name_is_public_for_the_shared_replay(app_env):
    with TestClient(make_app()) as c:
        r = c.get("/api/cards/by-name/Sol Ring")
        assert r.status_code in (200, 404)  # public either way — never 401
