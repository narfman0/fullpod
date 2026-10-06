"""Spectate (docs/spectate.md): the listing of public games live and recent,
and the rule that a live game's REST reads hide exactly what the socket
hides — so scrubbing back never shows a spectator a hand."""

import json
import time

import pytest
from helpers import boards as folded
from helpers import index_games, make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server.auth import UserStore


def _game(data_dir, game_id, *, owner, seat_people, visibility="public", finished=True, aborted=False, turns=1):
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
    ]
    for t in range(1, turns + 1):
        events.append(
            {"seq": len(events), "ts": 100.0 + t, "type": "engine.message", "data": {"text": f"— Turn {t} (x) —"}}
        )
    events.append(
        {
            "seq": len(events),
            "ts": 150.0,
            "type": "board.state",
            "seat": "You",
            "data": {"board": [{"name": "x", "life": 40}]},
        }
    )
    if finished:
        events.append(
            {
                "seq": len(events),
                "ts": 200.0,
                "type": "game.finished",
                "data": {"result": "over", "winner": "x", "aborted": aborted},
            }
        )
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return d


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'spectate.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    return tmp_path / "games"


def test_recent_lists_public_finished_games_only(app_env):
    games = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        users = UserStore()
        alice = users.upsert_by_email("alice@example.com")["user_id"]
        bob = users.upsert_by_email("bob@example.com")["user_id"]
        _game(games, "pub1", owner=alice, seat_people={"You": alice})
        _game(games, "priv1", owner=alice, seat_people={"You": alice}, visibility="private")
        _game(games, "left1", owner=alice, seat_people={"You": alice}, aborted=True)
        _game(games, "empty1", owner=alice, seat_people={"You": alice}, turns=0)
        _game(games, "paused1", owner=alice, seat_people={"You": alice}, finished=False)
        _game(games, "hid1", owner=alice, seat_people={"You": alice, "P2": bob})
        index_games(c)

        # Bob hid the pod game from his listing: it stays off the front page too
        sign_in(c, "bob@example.com")
        assert c.post("/api/games/hid1/hide", json={"hidden": True}).json()["hidden"] is True

        # a stranger sees the one public, finished, played game
        sign_in(c, "carol@example.com")
        r = c.get("/api/spectate")
        assert r.status_code == 200, r.text
        assert r.json()["live"] == []
        rows = r.json()["recent"]
        assert [g["game_id"] for g in rows] == ["pub1"]
        assert rows[0]["usd"] == 0 and "hidden" not in rows[0]  # a visitor's row: no spend, no hide state

        # the same for the owner — Spectate is what a visitor sees, never `all=`
        sign_in(c)
        assert [g["game_id"] for g in c.get("/api/spectate").json()["recent"]] == ["pub1"]


def test_live_lists_running_public_games_and_a_spectator_never_sees_a_hand(app_env):
    with TestClient(make_app()) as c:
        sign_in(c)
        public = c.post("/api/games", json={}).json()["game_id"]
        private = c.post("/api/games", json={"visibility": "private"}).json()["game_id"]
        # play the public game to its board: keep the hand, then it waits on
        # "what do you play?" with a board.state (hand and all) on the stream
        with c.websocket_connect(f"/ws/games/{public}") as ws:
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "decision.requested":
                    break
            ws.send_text(
                json.dumps({"type": "decision", "request_id": msg["event"]["data"]["request_id"], "choice": "yes"})
            )
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "board.state":
                    break
            ((_, own),) = folded([msg["event"]])  # the seat's first board: a delta from empty (#76)
            assert own[1]["hand"], "the host's own socket carries the hand"
            board_seq = msg["event"]["seq"]

            # the host's REST read is the host's view too
            mine = c.get(f"/api/games/{public}/board?at={board_seq}").json()["board"]
            assert mine[1]["hand"] and mine[1]["is_you"] is True

            live = c.get("/api/spectate").json()["live"]
            assert [g["game_id"] for g in live] == [public], "the private game is not listed"
            assert live[0]["live"] is True and live[0]["visibility"] == "public"

            # a spectator: the same game, hands stripped, the host's question a marker
            sign_in(c, "dave@example.com")
            events = c.get(f"/api/games/{public}/events").json()["events"]
            boards = folded(events)
            assert boards and all(p["hand"] == [] and p["is_you"] is False for _, b in boards for p in b)
            assert "Sun Titan" not in json.dumps(events), "no hand card anywhere in a spectator's read"
            assert not any(e["type"] == "decision.requested" for e in events)
            waiting = [e for e in events if e["type"] == "decision.waiting"]
            assert waiting and set(waiting[-1]["data"]) == {"seat", "kind", "request_id"}
            key = c.get(f"/api/games/{public}/board?at={board_seq}").json()["board"]
            assert key[1]["hand"] == [] and key[1]["is_you"] is False
            # ...and the signed-out share read hides the same
            c.cookies.clear()
            key = c.get(f"/api/share/games/{public}/board?at={board_seq}").json()["board"]
            assert key[1]["hand"] == []
            assert c.get(f"/api/share/games/{private}/events").status_code == 404

            # finish it: the record is read whole, as every replay is
            sign_in(c)
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "decision.requested":
                    break
            ws.send_text(
                json.dumps({"type": "decision", "request_id": msg["event"]["data"]["request_id"], "choice": "no"})
            )
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "game.finished":
                    break
        deadline = time.time() + 5
        while time.time() < deadline and c.get("/api/spectate").json()["live"]:
            time.sleep(0.05)
        sign_in(c, "dave@example.com")
        assert c.get("/api/spectate").json()["live"] == []
        key = c.get(f"/api/games/{public}/board?at={board_seq}").json()["board"]
        assert key[1]["hand"], "over: the replay shows every seat, as it always has"
