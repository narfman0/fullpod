"""End-to-end websocket tests over the scripted driver (tests/scripted_game.py)."""

import json

import pytest
from helpers import make_app, recv_until, sign_in
from starlette.testclient import TestClient


def test_demo_game_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]

        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            created = recv_until(ws, "game.created")
            assert created["data"]["players"] == ["You", "Haiku Rival"]

            req = recv_until(ws, "decision.requested")
            assert req["seat"] == "You"
            options = {o["id"] for o in req["data"]["options"]}
            assert options == {"yes", "no"}
            ws.send_text(json.dumps({"type": "decision", "request_id": req["data"]["request_id"], "choice": "yes"}))

            taken = recv_until(ws, "decision.taken")
            assert taken["data"]["choice"] == "yes"

            req2 = recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "decision", "request_id": req2["data"]["request_id"], "choice": "p1"}))

            finished = recv_until(ws, "game.finished")
            assert "Demo complete" in finished["data"]["result"]


def test_reconnect_catches_up_from_since(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]

        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            req = recv_until(ws, "decision.requested")
            last_seq = req["seq"]

        # Reconnect with since=last_seq: first event replayed is the request itself.
        with client.websocket_connect(f"/ws/games/{game_id}?since={last_seq}") as ws:
            assert json.loads(ws.receive_text())["type"] == "seat"
            msg = json.loads(ws.receive_text())
            assert msg["event"]["seq"] == last_seq
            assert msg["event"]["type"] == "decision.requested"
            ws.send_text(
                json.dumps({"type": "decision", "request_id": msg["event"]["data"]["request_id"], "choice": "no"})
            )
            taken = recv_until(ws, "decision.taken")
            assert taken["data"]["label"] == "Mulligan"


def test_unknown_game_closes_with_a_code_the_browser_can_see(tmp_path, monkeypatch):
    # The socket is accepted and then closed with 4004 — not refused at the
    # handshake (an HTTP 403), which a browser reports as a bare 1006 and the
    # client would treat as a network drop and retry forever.
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    from starlette.websockets import WebSocketDisconnect

    with TestClient(app) as client, client.websocket_connect("/ws/games/nope") as ws:
        with pytest.raises(WebSocketDisconnect) as info:
            ws.receive_text()
        assert info.value.code == 4004


def test_double_answer_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            req = recv_until(ws, "decision.requested")
            rid = req["data"]["request_id"]
            ws.send_text(json.dumps({"type": "decision", "request_id": rid, "choice": "yes"}))
            recv_until(ws, "decision.taken")
            ws.send_text(json.dumps({"type": "decision", "request_id": rid, "choice": "no"}))
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "error":
                    assert "already answered" in msg["message"]
                    return
            raise AssertionError("expected error for double answer")


def test_an_answer_the_question_does_not_offer_is_refused_and_it_stays_pending(tmp_path, monkeypatch):
    """A decision that isn't one the question takes — malformed (`amt:x`) or
    a marker with its own message (`__undo__:x`) — gets an error frame and
    never reaches the seat's loop; the question is still there to answer."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            rid = recv_until(ws, "decision.requested")["data"]["request_id"]
            for bad in ("amt:x", "__undo__:x", "pile:", "pay:a", "maybe"):
                ws.send_text(json.dumps({"type": "decision", "request_id": rid, "choice": bad}))
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error", msg
                assert "isn't one this question takes" in msg["message"]
            ws.send_text(json.dumps({"type": "decision", "request_id": rid, "choice": "yes"}))
            taken = recv_until(ws, "decision.taken")
            assert taken["data"]["request_id"] == rid
            assert taken["data"]["choice"] == "yes"


def test_abort_stops_game_and_emits_finished(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")  # demo is now blocked on the human
            assert client.delete(f"/api/games/{game_id}").json() == {"aborted": game_id}
            finished = recv_until(ws, "game.finished")
            assert finished["data"]["aborted"] is True
        # Gone from the registry: a second abort is a 404, and the driver task is done.
        assert client.delete(f"/api/games/{game_id}").status_code == 404
        assert app.state.registry.get(game_id) is None


def test_stops_message_is_acknowledged_and_demo_ignores_it(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "stops", "full_control": True}))
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "stops":
                    assert msg == {"type": "stops", "full_control": True, "applied": False}
                    break
            else:
                raise AssertionError("no stops ack")


def test_set_full_control_reaches_a_driver_with_the_setting():
    from types import SimpleNamespace

    from fullpod_server.game import Game

    g = Game(game_id="x", stream=None, router=None, driver=SimpleNamespace(full_control=False))  # type: ignore[arg-type]
    assert g.set_full_control(True) is True
    assert g.driver.full_control is True  # type: ignore[attr-defined]


def test_dropped_seat_is_auto_answered_after_grace(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.DISCONNECT_GRACE_S", 0.2)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        game = app.state.registry.get(game_id)
        game.human_seats = ["You", "P2"]  # a table: others are waiting on this seat
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            req = recv_until(ws, "decision.requested")
            assert game.connections.get("You") == 1
        # The socket closed with a decision pending: the server notices…
        for _ in range(100):
            if game.connections.get("You") == 0:
                break
            time.sleep(0.02)
        assert game.connections.get("You") == 0 and "You" in game.absent
        # …and after the grace answers it for us (the demo's mulligan → "No").
        for _ in range(100):
            if any(e.type == "decision.taken" for e in game.stream.snapshot()):
                break
            time.sleep(0.05)
        taken = next(e for e in game.stream.snapshot() if e.type == "decision.taken")
        assert taken.data["request_id"] == req["data"]["request_id"]
        assert any(
            "passing for them" in str(e.data.get("text")) for e in game.stream.snapshot() if e.type == "engine.message"
        )
        # Reconnecting cancels the watcher.
        with client.websocket_connect(f"/ws/games/{game_id}?since=0") as ws:
            recv_until(ws, "decision.taken", limit=200)
            for _ in range(100):
                if "You" not in game.absent:
                    break
                time.sleep(0.02)
            assert "You" not in game.absent
        client.delete(f"/api/games/{game_id}")


def test_undo_message_answers_pending_with_marker(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            req = recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "undo", "turns": 0}))
            taken = recv_until(ws, "decision.taken")
            assert taken["data"]["request_id"] == req["data"]["request_id"] and taken["data"]["choice"] == "__undo__:0"
            # nothing pending now → the next undo is refused
            ws.send_text(json.dumps({"type": "undo", "turns": 0}))
            for _ in range(50):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "error":
                    assert "pending" in msg["message"]
                    break
            else:
                raise AssertionError("no error for undo without a pending decision")
        client.delete(f"/api/games/{game_id}")


def test_stop_repeat_drops_the_repeat_and_says_how_far_it_got(tmp_path, monkeypatch):
    """The Stop beside "Repeating…" (docs/game-runtime.md "Decisions in
    play"): `{"type": "repeat", "times": 0}` drops the seat's repeat,
    answering nothing, and the stream says so (`repeat_ended`). With none
    running it is refused."""
    from fullpod_server.bridge_protocol import LoopStep, Repeat

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        game = app.state.registry.get(game_id)
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "repeat", "times": 0}))
            for _ in range(50):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "error":
                    assert "no repeat" in msg["message"]
                    break
            else:
                raise AssertionError("no error for a stop with nothing running")
            # Armed (the demo driver has no repeats of its own): now it stops.
            step = LoopStep(
                ("GAME_SELECT",), ("pick", "Basalt Monolith (activate)"), None, "Basalt Monolith (activate)"
            )
            game.driver.repeat_by_seat = {"You": Repeat((step,), 10, "Basalt Monolith", 17, 0, done=3)}
            ws.send_text(json.dumps({"type": "repeat", "times": 0}))
            for _ in range(50):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["data"].get("repeat_ended"):
                    assert msg["event"]["data"]["text"] == (
                        "Repeated the Basalt Monolith loop 3 of 10 times — you stopped it"
                    )
                    assert msg["event"]["seat"] == "You"
                    break
            else:
                raise AssertionError("no repeat_ended message")
            assert game.driver.repeat_by_seat == {}
        client.delete(f"/api/games/{game_id}")


def test_stop_holding_drops_the_hold_and_says_so(tmp_path, monkeypatch):
    """The Stop control (docs/board-ui.md "Hold Pass"): `{"until": null}`
    drops the seat's hold, answering nothing, and the stream says so
    (`hold_ended`, which is how the client's "Passing — holding…" ends).
    With no hold armed it is refused."""
    from fullpod_server.bridge_protocol import PassUntil

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        game = app.state.registry.get(game_id)
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "pass_until", "until": None}))
            for _ in range(50):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "error":
                    assert "no hold" in msg["message"]
                    break
            else:
                raise AssertionError("no error for a stop with nothing armed")
            # Armed (the demo driver has no holds of its own): now it stops.
            game.driver.pass_until_by_seat = {"You": PassUntil("holding for your turn", "my_turn")}
            ws.send_text(json.dumps({"type": "pass_until", "until": None}))
            for _ in range(50):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["data"].get("hold_ended"):
                    assert msg["event"]["data"]["text"] == "Stopped holding"
                    assert msg["event"]["seat"] == "You"
                    break
            else:
                raise AssertionError("no hold_ended message")
            assert game.driver.pass_until_by_seat == {}
        client.delete(f"/api/games/{game_id}")


def test_abandoned_table_is_aborted(tmp_path, monkeypatch):
    """Every human seat gone past the abandon window at a table: the game
    (not resumable — the demo is unseeded) is ended so pilots stop spending."""
    import time

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.DISCONNECT_GRACE_S", 0.1)
    app = make_app()
    app.state.registry.abandon_after = 0.3
    app.state.registry.abandon_after_solo = 0.3
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        game = app.state.registry.get(game_id)
        game.human_seats = ["You", "P2"]  # a table: the second seat never connects
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
        for _ in range(200):
            if app.state.registry.get(game_id) is None:
                break
            time.sleep(0.05)
        assert app.state.registry.get(game_id) is None
        assert any(
            e.type == "game.finished" and "Abandoned" in str(e.data.get("result")) for e in game.stream.snapshot()
        )


def test_abandoned_solo_game_that_cant_be_parked_waits(tmp_path, monkeypatch):
    """Leave a solo game the engine can't resume (a CPU seat; here the
    unseeded demo) and nothing happens to it: no clock, no auto-pass, it
    waits for its person, who rejoins from History."""
    import time

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.DISCONNECT_GRACE_S", 0.1)
    app = make_app()
    app.state.registry.abandon_after = 0.2
    app.state.registry.abandon_after_solo = 0.2
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        game = app.state.registry.get(game_id)
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            req = recv_until(ws, "decision.requested")
        time.sleep(0.8)
        assert app.state.registry.get(game_id) is game and game.running
        assert not any(e.type in ("game.finished", "game.parked") for e in game.stream.snapshot())
        assert game.router.pending_for("You") == [req["data"]["request_id"]]
        # Rejoining picks the same seat and the same question back up.
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            assert recv_until(ws, "decision.requested")["data"]["request_id"] == req["data"]["request_id"]
        client.delete(f"/api/games/{game_id}")


def test_solo_game_pauses_instead_of_auto_passing(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.DISCONNECT_GRACE_S", 0.1)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        game = app.state.registry.get(game_id)
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            req = recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "ping"}))
            for _ in range(20):
                if json.loads(ws.receive_text()).get("type") == "pong":
                    break
            else:
                raise AssertionError("no pong")
        time.sleep(0.6)
        assert game.solo and "You" in game.absent
        # nothing was answered for us: the decision is still pending
        assert not any(e.type == "decision.taken" for e in game.stream.snapshot())
        assert game.router.pending_for("You") == [req["data"]["request_id"]]
        client.delete(f"/api/games/{game_id}")


def test_concede_needs_an_engine_and_a_seat(tmp_path, monkeypatch):
    """The demo driver has no engine to concede to (409); a watcher of a
    public game has no seat to give up (403)."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
            assert client.post(f"/api/games/{game_id}/concede").status_code == 409
        assert client.post("/api/games/nope/concede").status_code == 404
        client.delete(f"/api/games/{game_id}")


def test_concede_tells_the_engine_and_releases_the_pending_question(tmp_path, monkeypatch):
    """With a driver that can concede: the engine is told for the seat's
    engine username, and the question the seat was sitting on is answered
    with the marker so its loop stops waiting on the browser."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        game = app.state.registry.get(game_id)
        conceded = []

        class Driver:
            async def concede(self, seat):
                conceded.append(seat)
                return True

        game.driver = Driver()
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            req = recv_until(ws, "decision.requested")
            assert client.post(f"/api/games/{game_id}/concede").json() == {"game_id": game_id, "seat": "You"}
            taken = recv_until(ws, "decision.taken")
            assert taken["data"]["request_id"] == req["data"]["request_id"]
            assert taken["data"]["choice"] == "__concede__"
        assert conceded == ["You"]
        client.delete(f"/api/games/{game_id}")


def _recv_refusal(ws, limit: int = 30) -> dict:
    """Receive until the socket refuses something; return the refusal."""
    for _ in range(limit):
        msg = json.loads(ws.receive_text())
        if msg["type"] == "error":
            return msg
    raise AssertionError("no error came back")


def _recv_error(ws, limit: int = 30) -> str:
    return str(_recv_refusal(ws, limit)["message"])


def _chat_events(app, game_id: str) -> list:
    return [e for e in app.state.registry.get(game_id).stream.snapshot() if e.type == "chat.message"]


def test_chat_reaches_every_socket_and_spectators_only_read(tmp_path, monkeypatch):
    """A seated human's line is an event on the stream: the sender's seat, the
    seat's name, and every socket on the game sees it — a spectator included.
    The spectator's own line is refused and appends nothing."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as host:
            recv_until(host, "decision.requested")
            sign_in(client, "dave@example.com")  # a public game: anyone signed in may watch
            with client.websocket_connect(f"/ws/games/{game_id}") as watcher:
                assert json.loads(watcher.receive_text())["seat"] is None
                host.send_text(json.dumps({"type": "chat", "text": "  good luck all  "}))
                said = recv_until(host, "chat.message")
                assert said["seat"] == "You"
                assert said["data"] == {"text": "good luck all", "name": "You"}
                assert recv_until(watcher, "chat.message")["seq"] == said["seq"]

                watcher.send_text(json.dumps({"type": "chat", "text": "deal me in"}))
                assert "Spectators" in _recv_error(watcher)
        assert [e.data["text"] for e in _chat_events(app, game_id)] == ["good luck all"]
        client.delete(f"/api/games/{game_id}")


def test_chat_off_at_this_table_refuses_even_a_seated_human(tmp_path, monkeypatch):
    """The composer is hidden when the host turned chat off; a hand-rolled
    client must not get around the choice."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={"rules": {"chat": False}}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "chat", "text": "hello?"}))
            assert "off at this table" in _recv_error(ws)
        assert _chat_events(app, game_id) == []
        client.delete(f"/api/games/{game_id}")


def test_chat_is_trimmed_bounded_and_rate_limited(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    from fullpod_server.routes.game_socket import CHAT_BURST, CHAT_MAX_CHARS

    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "chat", "text": "   "}))
            assert "characters" in _recv_error(ws)
            ws.send_text(json.dumps({"type": "chat", "text": "x" * (CHAT_MAX_CHARS + 1)}))
            assert "characters" in _recv_error(ws)
            for i in range(CHAT_BURST):
                ws.send_text(json.dumps({"type": "chat", "text": f"line {i}"}))
                assert recv_until(ws, "chat.message")["data"]["text"] == f"line {i}"
            ws.send_text(json.dumps({"type": "chat", "text": "one too many"}))
            # The refusal names the message it refuses, so the client can hand
            # the line back to the composer instead of losing it.
            refusal = _recv_refusal(ws)
            assert "Slow down" in refusal["message"] and refusal["kind"] == "chat"
        assert len(_chat_events(app, game_id)) == CHAT_BURST
        client.delete(f"/api/games/{game_id}")


def test_chat_is_refused_once_the_game_is_over(tmp_path, monkeypatch):
    """A finished game is a record, not a room."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            req = recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "decision", "request_id": req["data"]["request_id"], "choice": "yes"}))
            req2 = recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "decision", "request_id": req2["data"]["request_id"], "choice": "p1"}))
            recv_until(ws, "game.finished")
            ws.send_text(json.dumps({"type": "chat", "text": "gg"}))
            assert "over" in _recv_error(ws)
        assert _chat_events(app, game_id) == []


def test_chat_survives_a_since_resume_and_the_events_read(tmp_path, monkeypatch):
    """Chat is on the stream, so the reconnect and the REST read carry it
    like anything else."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "chat", "text": "back in a sec"}))
            seq = recv_until(ws, "chat.message")["seq"]
        with client.websocket_connect(f"/ws/games/{game_id}?since={seq}") as ws:
            hello = json.loads(ws.receive_text())
            # The hello says where the record stood, so the client can tell what
            # was already said from what is said while it watches.
            assert hello["type"] == "seat" and hello["last_seq"] >= seq
            msg = json.loads(ws.receive_text())
            assert msg["event"]["seq"] == seq and msg["event"]["type"] == "chat.message"
        events = client.get(f"/api/games/{game_id}/events").json()["events"]
        said = [e for e in events if e["type"] == "chat.message"]
        assert [e["data"]["text"] for e in said] == ["back in a sec"] and said[0]["seat"] == "You"
        client.delete(f"/api/games/{game_id}")


def test_forget_answers_reaches_the_driver_and_says_so(tmp_path, monkeypatch):
    """ "Forget remembered answers" (docs/board-ui.md): not an answer to
    anything — it goes to the driver between questions, and the stream says so
    where the log shows the questions coming back. A driver that keeps no
    answers (the demo) refuses it."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        game = app.state.registry.get(game_id)
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "forget_answers"}))
            for _ in range(50):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "error":
                    assert "forget" in msg["message"].lower()
                    break
            else:
                raise AssertionError("no error from a driver that remembers nothing")
            forgotten: list[str] = []

            async def forget(seat: str) -> bool:
                forgotten.append(seat)
                return True

            game.driver.forget_answers = forget
            ws.send_text(json.dumps({"type": "forget_answers"}))
            for _ in range(50):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["data"].get("text") == "Forgot the remembered answers":
                    assert msg["event"]["seat"] == "You"
                    break
            else:
                raise AssertionError("no engine.message for the forget")
            assert forgotten == ["You"]
        client.delete(f"/api/games/{game_id}")


def test_a_frame_over_the_cap_closes_the_socket_and_the_largest_real_ones_still_work(tmp_path, monkeypatch):
    """#122: the largest messages a client sends — a decision naming every
    attacker on a big board, a chat line at its cap in four-byte characters —
    are handled as ever; a frame over `WS_MAX_BYTES` closes the socket with
    1009 instead of being read."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    from starlette.websockets import WebSocketDisconnect

    from fullpod_server.routes.game_socket import CHAT_MAX_CHARS, WS_MAX_BYTES

    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        game_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{game_id}") as ws:
            rid = recv_until(ws, "decision.requested")["data"]["request_id"]
            attack = "atk:" + ",".join(f"p{i}>P{i % 4 + 1}" for i in range(250))
            ws.send_text(json.dumps({"type": "decision", "request_id": rid, "choice": attack}))
            assert "isn't one this question takes" in _recv_error(ws)  # refused as an answer, socket open
            line = "\U0001f409" * CHAT_MAX_CHARS
            ws.send_text(json.dumps({"type": "chat", "text": line}, ensure_ascii=False))
            assert recv_until(ws, "chat.message")["data"]["text"] == line
            ws.send_text(json.dumps({"type": "ping", "pad": "x" * WS_MAX_BYTES}))
            with pytest.raises(WebSocketDisconnect) as info:
                for _ in range(50):
                    ws.receive_text()
            assert info.value.code == 1009
        client.delete(f"/api/games/{game_id}")


def test_one_account_holds_a_bounded_number_of_game_sockets(tmp_path, monkeypatch):
    """#122: any public game takes a watcher, so one account's open game
    sockets are capped. A player's real use — their game in two tabs and a
    third watching someone else's — is far under it; past it the socket
    closes with 4429, and closing one frees a slot."""
    import contextlib

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    from starlette.websockets import WebSocketDisconnect

    from fullpod_server.routes.game_socket import MAX_SOCKETS_PER_ACCOUNT

    def hello(ws) -> dict:
        msg = json.loads(ws.receive_text())
        assert msg["type"] == "seat"
        return msg

    app = make_app()
    with TestClient(app) as client:
        sign_in(client, "dave@example.com")
        theirs = client.post("/api/games", json={}).json()["game_id"]
        sign_in(client, "tester@example.com")
        mine = client.post("/api/games", json={}).json()["game_id"]
        with contextlib.ExitStack() as stack:
            tab1 = stack.enter_context(client.websocket_connect(f"/ws/games/{mine}"))
            tab2 = stack.enter_context(client.websocket_connect(f"/ws/games/{mine}"))
            watching = stack.enter_context(client.websocket_connect(f"/ws/games/{theirs}"))
            assert hello(tab1)["seat"] == hello(tab2)["seat"] == "You"
            assert hello(watching)["seat"] is None
            for _ in range(MAX_SOCKETS_PER_ACCOUNT - 3):
                hello(stack.enter_context(client.websocket_connect(f"/ws/games/{theirs}")))
            with client.websocket_connect(f"/ws/games/{theirs}") as over:
                with pytest.raises(WebSocketDisconnect) as info:
                    over.receive_text()
                assert info.value.code == 4429
            # Another account is not counted against this one.
            sign_in(client, "dave@example.com")
            with client.websocket_connect(f"/ws/games/{theirs}") as owner_tab:
                assert hello(owner_tab)["seat"] == "You"
            sign_in(client, "tester@example.com")
        # Every socket closed: the count is back to nothing.
        assert app.state.game_sockets == {}
        with client.websocket_connect(f"/ws/games/{mine}") as again:
            assert hello(again)["seat"] == "You"
        client.delete(f"/api/games/{mine}")
        sign_in(client, "dave@example.com")
        client.delete(f"/api/games/{theirs}")


def test_one_account_holds_a_bounded_number_of_table_sockets(tmp_path, monkeypatch):
    """#126: the join page's socket (`/ws/tables/{code}`) holds a
    subscription for as long as the table is open, so one account's are
    capped like its game sockets — past `MAX_SOCKETS_PER_ACCOUNT` it closes
    with 4429 (and the page polls), and closing one frees a slot."""
    import contextlib

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    from starlette.websockets import WebSocketDisconnect

    from fullpod_server.routes.game_socket import MAX_SOCKETS_PER_ACCOUNT

    def hello(ws) -> dict:
        msg = json.loads(ws.receive_text())
        assert msg["type"] == "table"
        return msg

    app = make_app()
    with TestClient(app) as client:
        sign_in(client, "tester@example.com")
        code = client.post("/api/tables", json={"name": "Tester", "seats": 2}).json()["code"]
        with contextlib.ExitStack() as stack:
            for _ in range(MAX_SOCKETS_PER_ACCOUNT):
                hello(stack.enter_context(client.websocket_connect(f"/ws/tables/{code}")))
            with client.websocket_connect(f"/ws/tables/{code}") as over:
                with pytest.raises(WebSocketDisconnect) as info:
                    over.receive_text()
                assert info.value.code == 4429
            # Another account is not counted against this one.
            sign_in(client, "dave@example.com")
            with client.websocket_connect(f"/ws/tables/{code}") as theirs:
                hello(theirs)
            sign_in(client, "tester@example.com")
        assert app.state.table_sockets == {}
        with client.websocket_connect(f"/ws/tables/{code}") as again:
            hello(again)


def test_a_closed_table_socket_frees_its_slot_while_the_table_is_quiet(tmp_path, monkeypatch):
    """#128: the table socket never read from the client, so a closed tab
    held its slot until the table next changed, and a dozen reloads of a
    quiet join page locked the account out. The disconnect is read now and
    frees the slot at once."""
    import contextlib
    import time

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    from fullpod_server.routes.game_socket import MAX_SOCKETS_PER_ACCOUNT

    app = make_app()
    with TestClient(app) as client:
        tester = sign_in(client, "tester@example.com")
        code = client.post("/api/tables", json={"name": "Tester", "seats": 2}).json()["code"]
        with contextlib.ExitStack() as stack:
            for _ in range(MAX_SOCKETS_PER_ACCOUNT):
                ws = stack.enter_context(client.websocket_connect(f"/ws/tables/{code}"))
                assert json.loads(ws.receive_text())["type"] == "table"
                ws.close()  # the tab goes; the table does not change
            deadline = time.time() + 5
            while app.state.table_sockets.get(tester) and time.time() < deadline:
                time.sleep(0.02)
            assert not app.state.table_sockets.get(tester)
            with client.websocket_connect(f"/ws/tables/{code}") as again:
                assert json.loads(again.receive_text())["type"] == "table"


def test_the_served_websocket_frame_cap_is_the_one_the_route_enforces():
    """#122: uvicorn's own default is 16 MiB a frame and 32 queued, read into
    memory before any route sees them. The Dockerfile's CMD and `make server`
    pass `WS_MAX_BYTES` and `WS_MAX_QUEUE`, so a frame over the cap is refused
    at the protocol layer on the box and locally."""
    import re
    from pathlib import Path

    from fullpod_server.routes.game_socket import WS_MAX_BYTES, WS_MAX_QUEUE

    root = Path(__file__).resolve().parents[2]
    cmd = next(line for line in (root / "Dockerfile").read_text().splitlines() if line.startswith("CMD "))
    served = " ".join(json.loads(cmd[4:]))
    make = (root / "Makefile").read_text()
    server_target = re.search(r"^server:.*\n\t(.*)$", make, re.M).group(1)
    for command in (served, server_target):
        assert f"--ws-max-size {WS_MAX_BYTES}" in command, command
        assert f"--ws-max-queue {WS_MAX_QUEUE}" in command, command


def test_the_table_socket_lets_a_client_go_quietly(monkeypatch):
    """#130: the join page's socket (`_serve_table`) raised when the client
    went between a table change and its send (a send on a closed socket),
    and a reader (`_until_closed`) that failed instead of seeing the close
    was a task exception nobody retrieved. Both end the socket quietly."""
    import asyncio
    import gc

    from fullpod_server.routes import tables

    monkeypatch.setattr(tables, "public_view", lambda t, me: {"table_id": t["table_id"]})

    class Hub:
        def __init__(self):
            self.q: asyncio.Queue = asyncio.Queue()

        def subscribe(self, _table_id):
            return self.q

        def unsubscribe(self, _table_id, _q):
            self.q = None

    class Svc:
        def __init__(self):
            self.tables = self
            self.hub = Hub()

        def get(self, _table_id):
            return {"table_id": "t1", "status": "open"}

    class GoneOnSecondSend:
        sent = 0

        async def send_text(self, _text):
            self.sent += 1
            if self.sent > 1:
                raise RuntimeError('Cannot call "send" once a close message has been sent.')

        async def receive(self):
            await asyncio.sleep(3600)

    class ReaderFails:
        async def send_text(self, _text):
            pass

        async def receive(self):
            raise RuntimeError("the read failed")

    async def run() -> list:
        unretrieved: list = []
        asyncio.get_running_loop().set_exception_handler(lambda _loop, ctx: unretrieved.append(ctx))
        svc = Svc()
        svc.hub.q.put_nowait("changed")
        await tables._serve_table(GoneOnSecondSend(), svc, {"table_id": "t1"}, "me")
        assert svc.hub.q is None  # unsubscribed
        await tables._serve_table(ReaderFails(), Svc(), {"table_id": "t1"}, "me")
        await asyncio.sleep(0)
        gc.collect()
        await asyncio.sleep(0)
        return unretrieved

    assert asyncio.run(run()) == []
