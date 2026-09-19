"""The loop banner on the stream (docs/game-runtime.md "Decisions in play").

The detector itself is pure and tested in `test_bridge_protocol.py`; this is
the driver half — what `seat_loop.say_loop` appends when a seat has gone round
four times, and that a client reconnecting with `?since=` (the socket's
`stream.subscribe(since_seq=…)`) and a record read back from disk both carry
it. Nothing acts on it: no answer is changed, no opponent is asked anything.
"""

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.seat_loop import say_loop
from fullpod_server.seats import HUMAN_SEAT, HumanSeat
from fullpod_server.xmage_game import XMageGame

KIKI = "Select card to play or pass priority"


def _game(tmp_path):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.human_seats = [HumanSeat(seat=HUMAN_SEAT, user="You-1", dck=tmp_path / "x.dck", label="You")]
    return game, stream


def _activation(i: int) -> dict:
    return {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "context": "T7 Precombat Main (You-1a) YOUR_MAIN",
        "message": KIKI,
        "choices": [
            {"index": 0, "id": "p9", "name": "Kiki-Jiki, Mirror Breaker", "action": "activate"},
            {"index": 1, "id": f"p20{i}", "name": "Zealous Conscripts", "action": "activate"},
        ],
    }


async def test_the_fourth_repeat_posts_the_count_and_the_banner(tmp_path):
    game, stream = _game(tmp_path)
    h = game.human_seats[0]
    for i in range(4):
        await say_loop(game, h, _activation(i), {"choice": "0"})
    events = stream.snapshot(0)
    assert [e.type for e in events] == ["loop.detected", "engine.message"]
    assert all(e.seat == HUMAN_SEAT for e in events)
    assert events[0].data == {"key_label": "Kiki-Jiki, Mirror Breaker", "repeats": 4}
    assert (
        events[1].data["text"]
        == "Looks like you've gone infinite — Kiki-Jiki, Mirror Breaker 4 times with nothing between."
    )
    assert events[1].data["loop"] is True
    # Once per key per turn: the fifth and sixth pass say nothing more.
    for i in range(4, 6):
        await say_loop(game, h, _activation(i), {"choice": "0"})
    assert len(stream.snapshot(0)) == 2


async def test_a_resume_carries_it(tmp_path):
    """`?since=` on the socket is `stream.subscribe(since_seq=…)`, and a record
    read back from disk is what the REST reads and a replay see."""
    game, stream = _game(tmp_path)
    h = game.human_seats[0]
    await stream.append("engine.message", {"text": "— Turn 7 (You) —"})
    for i in range(4):
        await say_loop(game, h, _activation(i), {"choice": "0"})
    since = 1
    caught_up = []
    async for e in stream.subscribe(since_seq=since):
        caught_up.append(e)
        if len(caught_up) == len(stream.snapshot(since)):
            break
    assert [e.type for e in caught_up] == ["loop.detected", "engine.message"]
    reloaded = EventStream.load(tmp_path / "events.jsonl").snapshot(since)
    assert [(e.type, e.seat) for e in reloaded] == [("loop.detected", HUMAN_SEAT), ("engine.message", HUMAN_SEAT)]
    assert reloaded[0].data["repeats"] == 4


async def test_nothing_is_said_before_the_fourth_repeat(tmp_path):
    game, stream = _game(tmp_path)
    for i in range(3):
        await say_loop(game, game.human_seats[0], _activation(i), {"choice": "0"})
    assert stream.snapshot(0) == []
