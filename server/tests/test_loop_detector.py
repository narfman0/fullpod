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


class _Engine:
    """Just enough seat host for `XMageGame.answer`: it takes every answer."""

    async def call(self, method: str, args: dict, timeout: float | None = None) -> dict:
        return {"success": True}


async def test_a_pilots_answer_resets_the_person(tmp_path):
    """The reset seam is `XMageGame.answer`, which every seat's answer goes
    through — so an AI opponent's pass breaks a person's run exactly as another
    person's answer does. Live this is the only thing that can: a pilot's
    answers never reach `say_loop`."""
    game, stream = _game(tmp_path)
    game.client = _Engine()
    h = game.human_seats[0]
    pilot = HumanSeat(seat="P2", user="P2-1", dck=tmp_path / "p2.dck", label="Haiku")
    for i in range(3):
        await say_loop(game, h, _activation(i), {"choice": "0"})
    await game.answer(pilot, {"choice": "no"})
    for i in range(3, 6):
        await say_loop(game, h, _activation(i), {"choice": "0"})
    assert stream.snapshot(0) == [], "three, an opponent, three: no run of four"
    await say_loop(game, h, _activation(6), {"choice": "0"})
    assert [e.type for e in stream.snapshot(0)] == ["loop.detected", "engine.message"]


def test_the_opponents_reads_never_carry_it(tmp_path):
    """The banner and its count name a card in the looping seat's hand, so
    `games.redact` drops both for everyone else — the client's log filter is
    not what keeps them private (docs/game-runtime.md "Decisions in play")."""
    from fullpod_server.routes.games import redact

    humans = [HUMAN_SEAT, "P2"]
    count = {
        "type": "loop.detected",
        "seat": HUMAN_SEAT,
        "data": {"key_label": "Kiki-Jiki, Mirror Breaker", "repeats": 4},
    }
    banner = {
        "type": "engine.message",
        "seat": HUMAN_SEAT,
        "data": {"text": "Looks like you've gone infinite — …", "loop": True},
    }
    for e in (count, banner):
        assert redact(e, HUMAN_SEAT, humans) == e, "the seat looping sees its own"
        assert redact(e, "P2", humans) is None, "the other human is not told"
        assert redact(e, None, humans) is None, "nor is a spectator"
    # An ordinary seat-scoped message still passes, as it always has.
    plain = {"type": "engine.message", "seat": HUMAN_SEAT, "data": {"text": "Engine rejected that: no mana"}}
    assert redact(plain, "P2", humans) == plain
