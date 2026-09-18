"""The game driver's decision loop over the engine socket. A fake client
stands in for the SeatHost JVM."""

import asyncio
import json

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.seat_engine import SeatClient
from fullpod_server.seat_loop import human_loop
from fullpod_server.xmage_game import HumanSeat, XMageGame


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def call(self, cmd, args=None, timeout=None):
        self.calls.append((cmd, args or {}))
        return self.responses.pop(0)

    async def close(self):
        self.calls.append(("close", {}))


def _game(tmp_path, client):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.client = client
    game.display = {"You-1": "You"}
    return game, stream


async def test_loop_passes_empty_windows_emits_boards_and_ends(tmp_path):
    empty_window = {
        "ok": True,
        "action_pending": True,
        "action_type": "GAME_SELECT",
        "response_type": "boolean",
        "message": "Play instants and activated abilities",
        "context": "T1 Precombat Main/Precombat Main (You-1) YOUR_MAIN",
        "board": [{"name": "You-1", "is_you": True, "life": 40}],
        "game_seq": 3,
    }
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "Player You-1 is the winner"}
    client = FakeClient([empty_window, {"ok": True, "success": True}, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    result = await human_loop(game, h)
    assert result["game_over"]
    assert [c for c, _ in client.calls] == ["next_decision", "choose_action", "next_decision"]
    assert client.calls[1][1] == {"game_id": tmp_path.name, "seat": "You-1", "choice": "no"}
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    boards = [e for e in events if e["type"] == "board.state"]
    assert len(boards) == 1 and boards[0]["data"]["game_seq"] == 3
    # Cleanup ends the game on the host and closes the socket.
    client.responses.append({"ok": True, "ended": True})
    await game._cleanup()
    assert client.calls[-2:] == [("end_game", {"game_id": tmp_path.name}), ("close", {})]


async def test_rejected_answer_is_reported_and_the_question_asked_again(tmp_path):
    ask = {
        "ok": True,
        "action_pending": True,
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "message": "Pay {1}?",
        "context": "T2 Precombat Main/Precombat Main (You-1) YOUR_MAIN",
        "game_seq": 9,
    }
    over = {"ok": True, "action_pending": False, "game_over": True, "player_dead": True}
    client = FakeClient(
        [ask, {"ok": True, "success": False, "error": "nope", "error_code": "invalid_choice", "retryable": True}, over]
    )
    game, stream = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")

    async def answer_when_asked():
        for _ in range(100):
            pending = game.router.pending_for("You")
            if pending:
                game.router.answer(pending[0], "yes", seat="You")
                return
            await asyncio.sleep(0.01)

    result, _ = await asyncio.gather(human_loop(game, h), answer_when_asked())
    assert result["game_over"]
    assert client.calls[1] == ("choose_action", {"game_id": tmp_path.name, "seat": "You-1", "choice": "yes"})
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    notes = [e for e in events if e["type"] == "engine.message" and "rejected" in e["data"]["text"]]
    assert notes and notes[0]["seat"] == "You"


async def test_client_matches_responses_by_id_out_of_order():
    async def serve(reader, writer):
        first = json.loads(await reader.readline())
        second = json.loads(await reader.readline())
        # Answer the second request first.
        writer.write((json.dumps({"id": second["id"], "ok": True, "cmd": second["cmd"]}) + "\n").encode())
        writer.write((json.dumps({"id": first["id"], "ok": True, "cmd": first["cmd"]}) + "\n").encode())
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = SeatClient("127.0.0.1", port)
    await client.connect()
    a, b = await asyncio.gather(client.call("state"), client.call("ping"))
    assert a["cmd"] == "state" and b["cmd"] == "ping"
    await client.close()
    server.close()
    await server.wait_closed()


async def test_concede_mid_question_drops_it_and_asks_the_engine_what_happened(tmp_path):
    """Concede while a question is pending: the engine is told for the seat's
    engine name, the question is answered with the marker (no choose_action
    for it), and the loop's next result — game over — ends the seat."""
    ask = {
        "ok": True,
        "action_pending": True,
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "message": "Pay {1}?",
        "context": "T2 Precombat Main/Precombat Main (You-1) YOUR_MAIN",
        "game_seq": 9,
    }
    over = {"ok": True, "action_pending": False, "game_over": True, "player_dead": True, "winner": "AI1"}
    client = FakeClient([ask, {"ok": True}, over])
    game, stream = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    async def concede_when_asked():
        for _ in range(100):
            pending = game.router.pending_for("You")
            if pending:
                assert await game.concede("You")
                game.router.answer(pending[0], "__concede__", seat="You")
                return
            await asyncio.sleep(0.01)

    result, _ = await asyncio.gather(human_loop(game, h), concede_when_asked())
    assert result["game_over"]
    assert [c for c, _ in client.calls] == ["next_decision", "concede", "next_decision"]
    assert client.calls[1][1] == {"game_id": tmp_path.name, "seat": "You-1"}
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    taken = [e for e in events if e["type"] == "decision.taken"]
    assert taken and taken[0]["data"]["label"] == "Concede"


async def test_a_seat_out_at_a_table_watches_to_the_end(tmp_path):
    """Dead (or conceded) while another human plays on: the seat is marked
    out, gets boards from `state` until the game ends, and the session ends
    with the game, not with the first person out."""
    dead = {"ok": True, "action_pending": False, "player_dead": True, "timed_out": True}
    watching = {"ok": True, "action_pending": False, "player_dead": True, "game_seq": 20, "board": [{"name": "P2-1"}]}
    over = {"ok": True, "action_pending": False, "player_dead": True, "game_over": True, "winner": "P2-1"}
    client = FakeClient([dead, watching, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    other = HumanSeat(seat="P2", user="P2-1", dck=tmp_path / "y.dck", label="Pat")
    game.human_seats = [h, other]

    from fullpod_server import seat_loop

    real_sleep = asyncio.sleep
    seat_loop.asyncio.sleep = lambda s: real_sleep(0)  # type: ignore[assignment]
    try:
        result = await human_loop(game, h)
    finally:
        seat_loop.asyncio.sleep = real_sleep  # type: ignore[assignment]
    assert result["game_over"] and result["winner"] == "P2-1"
    assert [c for c, _ in client.calls] == ["next_decision", "state", "state"]
    assert game.out_seats == {"You"}
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    events = [e for e in events if e["type"] != "engine.message"]  # "Table ready in …"
    assert [e["type"] for e in events] == ["seat.out", "board.state"]
    assert events[0]["seat"] == "You" and events[0]["data"] == {"label": "You"}


async def test_the_last_person_out_ends_the_session(tmp_path):
    """Solo (or the last human standing) dead while AIs remain: the loop
    returns at once — an AI-only game plays to nobody."""
    dead = {"ok": True, "action_pending": False, "player_dead": True, "timed_out": True}
    client = FakeClient([dead])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]
    result = await human_loop(game, h)
    assert result["player_dead"] and not result.get("game_over")
    assert [c for c, _ in client.calls] == ["next_decision"]
