"""The game driver's decision loop over the engine socket. A fake client
stands in for the SeatHost JVM."""

import asyncio
import json

import pytest

from fullpod_server.bridge_protocol import EngineGameDied, make_pass_until
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.game import DRIVER_CRASHED, _run_driver
from fullpod_server.seat_engine import SeatClient
from fullpod_server.seat_loop import human_loop, human_loops
from fullpod_server.seats import AISeat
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
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([empty_window, {"ok": True, "success": True}, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    result = await human_loop(game, h)
    assert result["game_over"]
    assert [c for c, _ in client.calls] == ["next_decision", "choose_action", "next_decision"]
    # A window the driver skips is `held`: nobody was asked, the CPUs' window goes on.
    assert client.calls[1][1] == {"game_id": tmp_path.name, "seat": "You", "choice": "no", "held": True}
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
    assert client.calls[1] == ("choose_action", {"game_id": tmp_path.name, "seat": "You", "choice": "yes"})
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


async def test_a_dead_engine_socket_fails_the_waiting_seat_and_the_next_call_at_once():
    """A stall on the engine socket (docs/game-runtime.md "A stalled engine
    socket"): there is no per-seat connection to reconnect — the seats live
    inside the one JVM — so what the seat's loop must not do is hang. The
    long-poll it is waiting on fails the moment the socket goes, and a call
    made afterwards fails without waiting out its own timeout."""

    async def serve(reader, writer):
        await reader.readline()  # take the question and drop the connection
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = SeatClient("127.0.0.1", port)
    await client.connect()
    with pytest.raises(ConnectionError):
        await client.call("next_decision", {"timeout_ms": 60_000}, timeout=60)
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(client.call("state"), timeout=1)
    await client.close()
    server.close()
    await server.wait_closed()


async def test_a_dead_engine_socket_surfaces_on_the_stream_as_an_error(tmp_path):
    """And the seat's person hears about it: the loop lets the error out, the
    driver wrapper puts it on the stream (the board shows it), and the ops
    watchdog restarts the engine — the game ends, it does not sit silent."""

    class DeadClient:
        async def call(self, cmd, args=None, timeout=None):
            raise ConnectionError("seat host connection closed")

    game, stream = _game(tmp_path, DeadClient())
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    class Driver:
        async def run(self):
            await human_loops(game)

    with pytest.raises(ConnectionError):
        await _run_driver(Driver(), stream)
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    # A fixed line, not the exception's text (#128); the text is logged.
    assert [e["data"]["message"] for e in events if e["type"] == "error"] == [DRIVER_CRASHED]


DIED = {
    "ok": True,
    "action_pending": False,
    "engine_died": True,
    "error": "game thread died: java.lang.OutOfMemoryError: Java heap space",
}


async def test_a_dead_game_thread_is_a_crash_on_the_stream_not_a_draw(tmp_path):
    """Report fa5cec13dd: the engine's game thread died (out of heap) and the
    player read "Winner: Game is a draw". The host now says `engine_died`
    with the thread's cause instead of `game_over`; the seat's loop stops
    there, the driver puts the engine's sentence on the stream, and no
    game.finished is written — the game is paused, not over."""
    client = FakeClient([DIED])
    game, stream = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    class Driver:
        async def run(self):
            await game._play(0.0)

    with pytest.raises(EngineGameDied):
        await _run_driver(Driver(), stream)
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert not [e for e in events if e["type"] == "game.finished"]
    errors = [e["data"] for e in events if e["type"] == "error"]
    assert errors == [
        {
            "message": "The game engine crashed (game thread died: java.lang.OutOfMemoryError: Java heap space)."
            " Nobody won — the game is paused where it stopped; Resume it from the lobby.",
            "engine_died": True,
        }
    ]
    assert game.finished is False


async def test_a_seat_watching_from_out_hears_the_engine_die_too(tmp_path):
    """A seat already out polls `state`; a dead thread ends its watch the same
    way, instead of polling a game that will never end."""
    dead = {"ok": True, "action_pending": False, "player_dead": True}
    client = FakeClient([dead, DIED])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    other = HumanSeat(seat="P2", user="P2-1", dck=tmp_path / "y.dck", label="Pat")
    game.human_seats = [h, other]

    from fullpod_server import seat_loop

    real_sleep = asyncio.sleep
    seat_loop.asyncio.sleep = lambda s: real_sleep(0)  # type: ignore[assignment]
    try:
        with pytest.raises(EngineGameDied, match="OutOfMemoryError"):
            await human_loop(game, h)
    finally:
        seat_loop.asyncio.sleep = real_sleep  # type: ignore[assignment]
    assert [c for c, _ in client.calls] == ["next_decision", "state"]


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
    assert client.calls[1][1] == {"game_id": tmp_path.name, "seat": "You"}
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    taken = [e for e in events if e["type"] == "decision.taken"]
    assert taken and taken[0]["data"]["label"] == "Concede"


async def _wait_pending(game) -> str:
    """The request id this seat is being asked, once the loop gets there."""
    for _ in range(200):
        pending = game.router.pending_for("You")
        if pending:
            return pending[0]
        await asyncio.sleep(0.01)
    raise AssertionError("no decision was asked")


async def _answer_next(game, choice: str) -> None:
    game.router.answer(await _wait_pending(game), choice, seat="You")


def _priority(step: str, active: str, seq: int, **extra) -> dict:
    phase = "Combat" if step == "Declare Attackers" else step
    return {
        "ok": True,
        "action_pending": True,
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "message": "Play instants and activated abilities",
        "context": f"T3 {phase}/{step} ({active})",
        "choices": [{"index": 0, "id": "p1", "name": "Lightning Bolt", "action": "cast"}],
        "board": [{"name": "You-1", "is_you": True, "life": 40}, {"name": "AI1-1", "life": 40}],
        "game_seq": seq,
        **extra,
    }


async def test_pass_until_my_turn_passes_their_stops_as_logged_passes_then_asks_again(tmp_path):
    """Hold from the opponent's main phase (a spell they cast, not worth a
    response): their next spell, their Declare Attackers and End Turn stops
    — every window smart stops would ask at — are passed for the player,
    each on the log, and the hold ends at the first window of the player's
    own turn, which is asked as usual."""
    ok = {"ok": True, "success": True}
    their_main = _priority("Precombat Main", "AI1-1", 1, stack=[{"id": "s1", "name": "Sign in Blood"}])
    their_cast = _priority("Precombat Main", "AI1-1", 2, stack=[{"id": "s2", "name": "Cultivate"}])  # held through
    their_attack = _priority("Declare Attackers", "AI1-1", 3)  # a stop, empty stack: held through
    their_eot = _priority("End Turn", "AI1-1", 4)  # a stop: held through
    my_main = _priority("Precombat Main", "You-1", 5)  # my turn: asked
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([their_main, ok, their_cast, ok, their_attack, ok, their_eot, ok, my_main, ok, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    async def play():
        # First question: the held Pass menu. Second: my own main phase, pass.
        for marker in ("__pass_until__:my_turn", "no"):
            for _ in range(200):
                pending = game.router.pending_for("You")
                if pending:
                    game.router.answer(pending[0], marker, seat="You")
                    break
                await asyncio.sleep(0.01)

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    assert [c for c, _ in client.calls] == ["next_decision", "choose_action"] * 5 + ["next_decision"]
    assert all(args.get("choice") == "no" for c, args in client.calls if c == "choose_action")
    # The menu pick is the person's own pass; the hold's passes are `held`
    # (nobody asked), and the window it stops at is answered by the person.
    assert [args.get("held") for c, args in client.calls if c == "choose_action"] == [None, True, True, True, None]
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    requested = [e for e in events if e["type"] == "decision.requested"]
    assert [e["data"]["context"] for e in requested] == [their_main["context"], my_main["context"]]
    taken = [e["data"]["label"] for e in events if e["type"] == "decision.taken"]
    # The menu choice, the three held windows, then the ordinary pass: never silent.
    assert taken == ["Pass — holding for your turn"] * 4 + ["Pass / decline"]
    assert "You" not in game.pass_until_by_seat


async def test_a_no_to_losing_floating_mana_asks_the_window_it_opens(tmp_path):
    """#53: the engine asks "mana … will be lost. Pass anyway?" while passing
    a window for the seat, and a No opens that window. My own Declare
    Attackers is no stop, so the driver used to pass it again and the
    question came straight back — nine times with Savage Ventmaw's mana up.
    After a No the window is the person's; the one after it is passed as usual."""
    ok = {"ok": True, "success": True}
    my_attack = _priority("Declare Attackers", "You-1", 2)  # not a stop on my turn: passed, but for the No
    my_attack_again = _priority("Declare Attackers", "You-1", 3)  # past the No: the usual pass
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([_LOSE_MANA, ok, my_attack, ok, my_attack_again, ok, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    async def play():
        await _answer_next(game, "no")  # keep the mana
        await _answer_next(game, "no")  # the window it opened: pass

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    answers = [args for c, args in client.calls if c == "choose_action"]
    assert [(a.get("choice"), a.get("held")) for a in answers] == [("no", None), ("no", None), ("no", True)]
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    asked = [e["data"]["context"] for e in events if e["type"] == "decision.requested"]
    assert asked == [_LOSE_MANA["context"], my_attack["context"]]


async def test_a_no_to_losing_floating_mana_drops_the_hold_that_would_pass_its_window(tmp_path):
    """Holding for my turn with mana floating: each held pass asks the
    question, and the window a No opens would be the hold's to pass."""
    ok = {"ok": True, "success": True}
    their_main = _priority("Precombat Main", "AI1-1", 2)  # the hold covers this, but for the No
    lose = {**_LOSE_MANA, "context": "T3 Precombat Main/Precombat Main (AI1-1)"}
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([lose, ok, their_main, ok, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]
    hold = make_pass_until("my_turn", their_main, "You-1", "AI1-1")
    assert hold.covers(their_main) and not hold.reached(their_main) and not hold.reached(lose)
    game.pass_until_by_seat["You"] = hold

    async def play():
        await _answer_next(game, "no")
        await _answer_next(game, "no")

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    assert [args.get("held") for c, args in client.calls if c == "choose_action"] == [None, None]
    assert "You" not in game.pass_until_by_seat


_LOSE_MANA = {
    "ok": True,
    "action_pending": True,
    "action_type": "GAME_ASK",
    "response_type": "boolean",
    "message": "You still have mana in your mana pool and it will be lost. Pass anyway?",
    "context": "T3 Combat/Declare Attackers (You-1)",
    "game_seq": 1,
}


async def test_take_back_calls_the_engine_and_asks_the_window_again(tmp_path):
    """The take-back marker (the action bar's "Take back") is the engine's
    take_back; the same window comes back re-rendered and is asked again."""
    ok = {"ok": True, "success": True}
    tapped = {**_priority("Precombat Main", "You-1", 1), "can_take_back": True}
    untapped = _priority("Precombat Main", "You-1", 1)
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([tapped, {"success": True}, untapped, ok, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    async def play():
        for marker in ("__take_back__", "no"):
            for _ in range(200):
                pending = game.router.pending_for("You")
                if pending:
                    game.router.answer(pending[0], marker, seat="You")
                    break
                await asyncio.sleep(0.01)

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    assert [c for c, _ in client.calls] == [
        "next_decision",
        "take_back",
        "next_decision",
        "choose_action",
        "next_decision",
    ]
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    requested = [e for e in events if e["type"] == "decision.requested"]
    assert requested[0]["data"]["can_take_back"] is True and "can_take_back" not in requested[1]["data"]
    taken = [e["data"]["label"] for e in events if e["type"] == "decision.taken"]
    assert taken == ["Take back the mana tapped", "Pass / decline"]


async def test_pass_until_prev_end_step_ends_on_an_empty_end_step_and_asks_my_main(tmp_path):
    """The previous seat's end step arrives with nothing castable: the driver
    passes it silently, and the hold must end there — not stay armed and pass
    the player's own main phase (which it did until 2026-09-19, when End Turn
    windows first reached the seat)."""
    ok = {"ok": True, "success": True}
    their_main = _priority("Declare Attackers", "AI1-1", 1)  # a stop on their turn; the menu: hold until AI1's end step
    their_eot_empty = {
        **_priority("End Turn", "AI1-1", 2),
        "response_type": "boolean",
        "choices": [],
    }  # nothing castable: passed silently
    my_main = _priority("Precombat Main", "You-1", 3)  # my turn: asked, the hold gone
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([their_main, ok, their_eot_empty, ok, my_main, ok, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]
    game.ai_seats = [AISeat(seat="AI-1", user="AI1-1", deck={}, dck=tmp_path / "a.dck", label="A")]

    async def play():
        for marker in ("__pass_until__:prev_end_step", "no"):
            for _ in range(200):
                pending = game.router.pending_for("You")
                if pending:
                    game.router.answer(pending[0], marker, seat="You")
                    break
                await asyncio.sleep(0.01)

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [e["data"]["context"] for e in events if e["type"] == "decision.requested"] == [
        their_main["context"],
        my_main["context"],
    ]
    taken = [e["data"]["label"] for e in events if e["type"] == "decision.taken"]
    assert taken == ["Pass — holding for the previous seat's end step", "Pass / decline"]
    assert "You" not in game.pass_until_by_seat


async def test_pass_until_survives_a_real_decision_and_keeps_passing(tmp_path):
    """A question that isn't plain priority mid-hold (here: blocks, the
    opponent attacked) is asked, never eaten — and the hold lives through it
    (XMage's F9): the request says so, and once blocks are answered the loop
    goes back to passing until the player's own turn."""
    ok = {"ok": True, "success": True}
    armed = _priority("Precombat Main", "AI1-1", 1, stack=[{"id": "s1", "name": "Sign in Blood"}])
    blocks = {**_priority("Declare Blockers", "AI1-1", 2), "combat_phase": "declare_blockers"}
    their_eot = _priority("End Turn", "AI1-1", 3)  # after the blocks: still held through
    my_main = _priority("Precombat Main", "You-1", 4)  # my turn: asked, the hold done
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([armed, ok, blocks, ok, their_eot, ok, my_main, ok, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    async def play():
        # The menu choice, no blocks, then the ordinary pass on my own turn.
        for marker in ("__pass_until__:my_turn", "no", "no"):
            await _answer_next(game, marker)

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    requested = [e for e in events if e["type"] == "decision.requested"]
    assert [e["data"]["context"] for e in requested] == [armed["context"], blocks["context"], my_main["context"]]
    # The blocks question carries the armed hold; my own window doesn't.
    assert requested[1]["data"]["holding"] == "holding for your turn"
    assert "holding" not in requested[2]["data"]
    taken = [e["data"]["label"] for e in events if e["type"] == "decision.taken"]
    # The menu's own pass, the blocks answer, the held End Turn pass, my pass.
    assert taken[0] == "Pass — holding for your turn"
    assert taken[2] == "Pass — holding for your turn"
    assert "You" not in game.pass_until_by_seat


async def test_stop_holding_during_a_question_ends_the_hold(tmp_path):
    """The "Stop" control (`Game.stop_pass_until` drops the hold from
    `pass_until_by_seat`) while a mid-hold question is on screen: the window
    after it is asked as usual instead of being passed."""
    ok = {"ok": True, "success": True}
    armed = _priority("Precombat Main", "AI1-1", 1, stack=[{"id": "s1", "name": "Sign in Blood"}])
    blocks = {**_priority("Declare Blockers", "AI1-1", 2), "combat_phase": "declare_blockers"}
    their_eot = _priority("End Turn", "AI1-1", 3)  # the hold is gone: asked, not passed
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([armed, ok, blocks, ok, their_eot, ok, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    async def play():
        await _answer_next(game, "__pass_until__:my_turn")
        await _wait_pending(game)  # the blocks question, with the hold still on
        assert game.pass_until_by_seat["You"].kind == "my_turn"
        game.pass_until_by_seat.pop("You")  # the player taps Stop
        await _answer_next(game, "no")
        await _answer_next(game, "no")

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [e["data"]["context"] for e in events if e["type"] == "decision.requested"] == [
        armed["context"],
        blocks["context"],
        their_eot["context"],
    ]
    taken = [e["data"]["label"] for e in events if e["type"] == "decision.taken"]
    assert taken.count("Pass — holding for your turn") == 1  # only the menu's own pass


async def test_pass_until_stack_resolves_passes_through_the_triggers_resolution_adds(tmp_path):
    """Report 4e5cd87f03: armed at two items, the hold keeps passing while
    the stack it was armed against resolves into triggers — including one
    that asks the person something, which is asked with the hold still on
    — and ends only when the stack is empty."""
    ok = {"ok": True, "success": True}
    wrath = {"id": "s1", "name": "Wrath of God", "kind": "spell"}
    ping = {"id": "s2", "name": "Ability", "source_card": "Soul Warden", "kind": "triggered"}
    meren = {"id": "s3", "name": "Ability", "source_card": "Meren of Clan Nel Toth", "kind": "triggered"}
    armed = _priority("Precombat Main", "AI1-1", 1, stack=[ping, wrath])
    after_ping = _priority("Precombat Main", "AI1-1", 2, stack=[wrath])
    # Wrath resolved: Meren's trigger asks the person for a target, and then
    # sits on the stack with two more triggers under it.
    target = {
        **_priority("Precombat Main", "AI1-1", 3, stack=[ping, ping | {"id": "s4"}]),
        "action_type": "GAME_TARGET",
        "message": "Choose target creature card",
    }
    three_triggers = _priority("Precombat Main", "AI1-1", 4, stack=[meren, ping, ping | {"id": "s4"}])
    two_triggers = _priority("Precombat Main", "AI1-1", 5, stack=[ping, ping | {"id": "s4"}])
    one_trigger = _priority("Precombat Main", "AI1-1", 6, stack=[ping | {"id": "s4"}])
    empty = _priority("End Turn", "AI1-1", 7)  # reached at their End Turn stop: asked, not passed
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient(
        [armed, ok, after_ping, ok, target, ok, three_triggers, ok, two_triggers, ok, one_trigger, ok, empty, ok, over]
    )
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    async def play():
        for marker in ("__pass_until__:stack_resolves", "0", "no"):
            await _answer_next(game, marker)

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    requested = [e for e in events if e["type"] == "decision.requested"]
    assert [e["data"]["context"] for e in requested] == [armed["context"], target["context"], empty["context"]]
    assert requested[1]["data"]["holding"] == "holding for the stack to resolve"
    assert "holding" not in requested[2]["data"]
    taken = [e["data"]["label"] for e in events if e["type"] == "decision.taken"]
    assert taken.count("Pass — holding for the stack to resolve") == 5  # the marker's own pass and four held
    assert "You" not in game.pass_until_by_seat


async def test_pass_until_stack_resolves_still_ends_at_a_response(tmp_path):
    """The one hold a question ends: it was armed against a stack, so a
    seat's response on it — a new spell — is the end of its premise."""
    ok = {"ok": True, "success": True}
    armed = _priority("Precombat Main", "You-1", 1, stack=[{"id": "s1", "name": "Cultivate", "kind": "spell"}])
    target = {
        **_priority(
            "Precombat Main",
            "You-1",
            2,
            stack=[{"id": "s2", "name": "Bolt", "kind": "spell"}, {"id": "s1", "name": "Cultivate", "kind": "spell"}],
        ),
        "action_type": "GAME_TARGET",
    }
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient([armed, ok, target, ok, over])
    game, _ = _game(tmp_path, client)
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]

    async def play():
        for marker in ("__pass_until__:stack_resolves", "no"):
            await _answer_next(game, marker)

    result, _ = await asyncio.gather(human_loop(game, h), play())
    assert result["game_over"]
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    requested = [e for e in events if e["type"] == "decision.requested"]
    assert [e["data"]["context"] for e in requested] == [armed["context"], target["context"]]
    assert "holding" not in requested[1]["data"]  # dropped before the question
    assert "You" not in game.pass_until_by_seat


def test_prev_seat_user_is_the_seat_before_yours_in_table_order(tmp_path):
    from fullpod_server.seats import AISeat

    game, _ = _game(tmp_path, FakeClient([]))
    host = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    guest = HumanSeat(seat="P2", user="P2-1", dck=tmp_path / "y.dck", label="Pat")
    game.human_seats = [host, guest]
    game.ai_seats = [AISeat(seat="AI-1", user="AI1-1", deck={}, dck=tmp_path / "a.dck", label="A")]
    # The engine's board says who plays before you: the seat with the highest turn_order.
    board = [
        {"name": "You-1", "turn_order": 0, "is_you": True},
        {"name": "AI1-1", "turn_order": 1},
        {"name": "P2-1", "turn_order": 2},
    ]
    assert game.prev_seat_user("You", {"board": board}) == "P2-1"
    assert game.prev_seat_user("AI-1", {"board": board}) is None
    # No board (an older engine): the seating order, wrapping.
    assert game.prev_seat_user("You") == "AI1-1"
    assert game.prev_seat_user("P2") == "You-1"
    game.ai_seats = []
    game.human_seats = [host]
    assert game.prev_seat_user("You") is None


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


async def test_a_reply_over_64_kib_is_read_whole():
    """Report 11da84c086: a 28-land Aftermath Analyst return made the seat's
    next_decision reply longer than asyncio's default 64 KiB line limit; the
    reader raised, and the game was abandoned as "seat host connection
    closed" with the engine alive. The client's limit is its own, far above
    any board."""
    big = "x" * 200_000

    async def serve(reader, writer):
        req = json.loads(await reader.readline())
        writer.write((json.dumps({"id": req["id"], "ok": True, "board": big}) + "\n").encode())
        await writer.drain()
        await reader.readline()  # until the client closes
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = SeatClient("127.0.0.1", port)
    await client.connect()
    reply = await client.call("next_decision")
    assert reply["board"] == big and client.reconnects == 0
    await client.close()
    server.close()
    await server.wait_closed()


async def test_a_reply_the_reader_cannot_take_is_asked_again_on_a_new_socket():
    """With a limit the test can overrun: the first socket's reply is over
    it, so the read is asked again over a fresh connection and the seat gets
    its answer — the JVM and the seats are alive, only the socket's reader
    failed. An answer is never resent (the host has taken it) and its error
    says what happened, not that the connection closed; the call after it
    reconnects again."""
    connections = 0

    async def serve(reader, writer):
        nonlocal connections
        connections += 1
        mine = connections
        while line := await reader.readline():
            req = json.loads(line)
            if mine == 1 or req["cmd"] == "choose_action":
                reply = {"id": req["id"], "ok": True, "pad": "x" * 4096}
            else:
                reply = {"id": req["id"], "ok": True, "cmd": req["cmd"], "socket": mine}
            writer.write((json.dumps(reply) + "\n").encode())
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = SeatClient("127.0.0.1", port, limit=1024)
    await client.connect()
    reply = await client.call("next_decision", {"seat": "You-1"})
    assert reply["cmd"] == "next_decision" and reply["socket"] == 2 and client.reconnects == 1
    with pytest.raises(ConnectionError, match="could not be read") as err:
        await client.call("choose_action", {"choice": "yes"})
    assert "connection closed" not in str(err.value)
    reply = await client.call("state")
    assert reply["socket"] == 3 and client.reconnects == 2
    await client.close()
    server.close()
    await server.wait_closed()


class _TableClient:
    """Two seats: the host is thinking (never answers), the guest is asked
    a question until it answers it, then the game is over."""

    def __init__(self, question: dict):
        self.question = question
        self.calls: list[tuple[str, dict]] = []
        self.answered = False

    async def call(self, cmd, args=None, timeout=None):
        args = args or {}
        self.calls.append((cmd, args))
        if cmd == "next_decision" and args.get("seat") == "You":
            await asyncio.sleep(3600)
        if cmd == "next_decision":
            if self.answered:
                return {"ok": True, "action_pending": False, "game_over": True, "winner": "P2-1"}
            return self.question
        if cmd == "choose_action":
            self.answered = True
        return {"ok": True, "success": True}

    async def close(self):
        pass


@pytest.mark.parametrize(
    "bad", ["amt:x", "__undo__:x", "__undo__:²", "pile:", "pay:a", "amts:1,x", "__repeat__:²", "__undo__:9"]
)
async def test_a_malformed_answer_is_asked_again_and_never_ends_the_table(tmp_path, bad):
    """One seat's unreadable answer — something that got past the socket's
    check — is refused to that seat and the question asked again; it never
    raises out of its loop, which would cancel every other seat's
    (`human_loops`) and end the table."""
    client = _TableClient(_priority("Precombat Main", "P2-1", 1))
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.client = client
    game.display = {"You-1": "Host", "P2-1": "Guest"}
    host = HumanSeat(seat="You", user="You-1", dck=tmp_path / "a.dck", label="Host")
    guest = HumanSeat(seat="P2", user="P2-1", dck=tmp_path / "b.dck", label="Guest")
    game.human_seats = [host, guest]

    async def guest_answers(choice: str) -> None:
        for _ in range(300):
            pending = game.router.pending_for("P2")
            if pending:
                assert game.router.answer(pending[0], choice, seat="P2")
                return
            await asyncio.sleep(0.01)
        raise AssertionError("the guest was never asked")

    async def guest_plays() -> None:
        await guest_answers(bad)
        await guest_answers("idx:0")

    result, _ = await asyncio.wait_for(asyncio.gather(human_loops(game), guest_plays()), 10)
    assert result["game_over"]
    guest_calls = [c for c, a in client.calls if a.get("seat") == "P2"]
    # The bad answer reached neither the engine nor a rollback: asked again, then the real one.
    assert guest_calls == ["next_decision", "next_decision", "choose_action", "next_decision"], guest_calls
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    said = [e["data"]["text"] for e in events if e["type"] == "engine.message" and e.get("seat") == "P2"]
    # (A repeat count that isn't a number arms one, which here has no round to repeat.)
    expected = "Nothing to repeat" if bad.startswith("__repeat__") else "isn't one this question takes"
    assert any(expected in t for t in said), said


async def test_the_router_takes_from_a_browser_only_what_the_question_offers(tmp_path):
    """`DecisionRouter.offers`: an offered option id, or what the request's
    `accepts` allows; an `accepts` that raises is a refusal, not a crash."""
    from fullpod_server.decisions import DecisionOption

    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    router = DecisionRouter(stream=stream)

    def accepts(choice: str) -> bool:
        if choice == "boom":
            raise ValueError(choice)
        return choice == "amt:2"

    ask = asyncio.create_task(router.ask("You", "How many?", [DecisionOption("amt:1", "1")], accepts=accepts))
    await asyncio.sleep(0)
    (rid,) = router.pending_for("You")
    assert router.offers(rid, "amt:1")
    assert router.offers(rid, "amt:2")
    assert not router.offers(rid, "amt:x")
    assert not router.offers(rid, "boom")
    assert not router.offers("nope", "amt:1")
    assert router.answer(rid, "amt:2", seat="You")
    assert await ask == "amt:2"
    assert not router.offers(rid, "amt:1")  # answered: nothing pending to take it
