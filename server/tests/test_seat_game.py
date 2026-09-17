"""The seat driver: the same decision handling as the bridge driver, over
one socket. A fake client stands in for the SeatHost JVM."""

import asyncio
import json

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.seat_engine import SeatClient
from fullpod_server.seat_game import SeatGame
from fullpod_server.xmage_game import HumanSeat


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
    game = SeatGame(stream, DecisionRouter(stream=stream), tmp_path, server_host="h", server_port=1)
    game.client = client
    game._display = {"You-1": "You"}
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
    result = await game._human_loop(h)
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

    result, _ = await asyncio.gather(game._human_loop(h), answer_when_asked())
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
