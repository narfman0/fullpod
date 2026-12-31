"""The loop banner on the stream (docs/game-runtime.md "Decisions in play").

The detector itself is pure and tested in `test_bridge_protocol.py`; this is
the driver half — what `seat_loop.say_loop` appends when a seat has gone round
four times, and that a client reconnecting with `?since=` (the socket's
`stream.subscribe(since_seq=…)`) and a record read back from disk both carry
it. The banner changes no answer and asks no opponent anything.

The second half is "Repeat ×N": `human_loop` giving the round's answers again
over a seat host that asks the loop's questions, and everything that ends it.

The third is the round that needs no count and goes through a stack of its
own (#99): the Great Oak Guardian loop, its triggers passed with the "until
the stack resolves" hold.
"""

import asyncio

import basalt_loop as basalt
import guardian_loop as guardian

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.seat_loop import human_loop, say_loop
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
    # The banner, and — four of one answer being a round of one, gone round
    # more than twice — the round a "Repeat ×N" would give again.
    assert [e.type for e in events] == ["loop.detected", "engine.message", "loop.repeatable"]
    assert all(e.seat == HUMAN_SEAT for e in events)
    assert events[2].data == {"steps": ["Kiki-Jiki, Mirror Breaker (activate)"]}
    assert events[0].data == {"key_label": "Kiki-Jiki, Mirror Breaker", "repeats": 4}
    assert (
        events[1].data["text"]
        == "Looks like you've gone infinite — Kiki-Jiki, Mirror Breaker 4 times with nothing between."
    )
    assert events[1].data["loop"] is True
    # Once per key per turn: the fifth and sixth pass say nothing more.
    for i in range(4, 6):
        await say_loop(game, h, _activation(i), {"choice": "0"})
    assert len(stream.snapshot(0)) == 3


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
    assert [e.type for e in caught_up] == ["loop.detected", "engine.message", "loop.repeatable"]
    reloaded = EventStream.load(tmp_path / "events.jsonl").snapshot(since)
    assert [(e.type, e.seat) for e in reloaded] == [
        ("loop.detected", HUMAN_SEAT),
        ("engine.message", HUMAN_SEAT),
        ("loop.repeatable", HUMAN_SEAT),
    ]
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
    assert [e.type for e in stream.snapshot(0)] == ["loop.detected", "engine.message", "loop.repeatable"]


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
    offer = {"type": "loop.repeatable", "seat": HUMAN_SEAT, "data": {"steps": ["Kiki-Jiki, Mirror Breaker (activate)"]}}
    for e in (count, banner, offer):
        assert redact(e, HUMAN_SEAT, humans) == e, "the seat looping sees its own"
        assert redact(e, "P2", humans) is None, "the other human is not told"
        assert redact(e, None, humans) is None, "nor is a spectator"
    # An ordinary seat-scoped message still passes, as it always has.
    plain = {"type": "engine.message", "seat": HUMAN_SEAT, "data": {"text": "Engine rejected that: no mana"}}
    assert redact(plain, "P2", humans) == plain


# --- "Repeat ×N" through the seat's loop ---


class _Table:
    """A seat host playing the Basalt Monolith loop (tests/basalt_loop.py): it
    asks the round's next question until that one is answered, and takes every
    answer. `ask` swaps in another question once `n` answers are in; `reject`
    turns the answer after `n` away once; `at` runs a callback when the
    question after `n` answers is first asked. From `shuffle_from` answers on
    the menus come back in another order. `loop` is another loop's questions
    (tests/guardian_loop.py)."""

    def __init__(self, shuffle_from: int | None = None, loop=basalt):
        self.answers: list[dict] = []
        self.shuffle_from = shuffle_from
        self.loop = loop
        self.ask: dict[int, dict] = {}
        self.reject: set[int] = set()
        self.at: dict[int, object] = {}

    def question(self) -> dict:
        n = len(self.answers)
        return self.ask.get(n) or self.loop.question(n, shuffle_from=self.shuffle_from)

    async def call(self, method: str, args: dict, timeout: float | None = None) -> dict:
        n = len(self.answers)
        if method == "next_decision":
            if n in self.at:
                self.at.pop(n)()  # type: ignore[operator]
            return self.question()
        assert method == "choose_action", method
        if n in self.reject:
            self.reject.discard(n)
            return {"success": False, "error": "not now", "retryable": True}
        self.answers.append({k: v for k, v in args.items() if k not in ("game_id", "seat")})
        return {"success": True}


async def _asked(game) -> str:
    for _ in range(500):
        pending = game.router.pending_for(HUMAN_SEAT)
        if pending:
            return pending[0]
        await asyncio.sleep(0.005)
    raise AssertionError("the seat was not asked anything")


async def _repeat(tmp_path, table: _Table, times: int, by_hand: int = 8, at: dict | None = None, hand=basalt.by_hand):
    """Go round by hand until the banner offers the round (two rounds), send
    "Repeat ×times", and come back when the person is asked something again:
    the game, its stream, and what the open question is. `at[n]` is called
    with the game when the question after `n` answers is first asked; `hand`
    is how the person answers each question (`by_hand` of them)."""
    game, stream = _game(tmp_path)
    game.client = table
    for n, then in (at or {}).items():
        table.at[n] = lambda then=then: then(game)
    h = game.human_seats[0]
    seat = asyncio.create_task(human_loop(game, h))
    try:
        for _ in range(by_hand):
            rid = await _asked(game)
            game.router.answer(rid, hand(table.question()), seat=HUMAN_SEAT)
            while rid in game.router.pending_for(HUMAN_SEAT):
                await asyncio.sleep(0)
        game.router.answer(await _asked(game), f"__repeat__:{times}", seat=HUMAN_SEAT)
        await asyncio.sleep(0.05)
        rid = await _asked(game)
        asked = next(e for e in reversed(stream.snapshot(0)) if e.type == "decision.requested")
        assert asked.data["request_id"] == rid
        return game, stream, asked.data["message"]
    finally:
        seat.cancel()
        await asyncio.gather(seat, return_exceptions=True)


def _said(stream) -> list[str]:
    return [e.data["text"] for e in stream.snapshot(0) if e.type == "engine.message" and "repeat" in str(e.data)]


async def test_repeat_gives_the_round_again_n_times_and_hands_the_next_question_back(tmp_path):
    """Two rounds by hand, the banner, the offer, "Repeat ×10": ten more
    rounds reach the engine as forty ordinary answers — each a logged
    `decision.taken` with the label the same answer has by hand, picked by
    name on menus that have moved — and the forty-first question is asked."""
    table = _Table(shuffle_from=8)
    game, stream, asked = await _repeat(tmp_path, table, 10)
    # By hand the answers are the person's own. Replayed, each is `held`
    # (#97): nobody is asked while a repeat runs, so the CPUs' think window
    # goes on across it and its ceiling bounds the whole run, where a plain
    # answer gave three CPUs a fresh cap at every one of the forty.
    assert table.answers[:8] == basalt.ROUND_ARGS * 2
    assert table.answers[8:] == [{**a, "held": True} for a in basalt.ROUND_ARGS_SHUFFLED * 10]
    events = stream.snapshot(0)
    offer = next(e for e in events if e.type == "loop.repeatable")
    assert offer.data == {"steps": basalt.ROUND_LABELS} and offer.seat == HUMAN_SEAT
    taken = [e.data["label"] for e in events if e.type == "decision.taken"]
    assert taken == basalt.ROUND_LABELS * 2 + ["Repeat the loop ×10"] + basalt.ROUND_LABELS * 10
    assert _said(stream) == ["Repeating the Basalt Monolith loop ×10", "Repeated the Basalt Monolith loop 10 times"]
    armed = next(e for e in events if e.type == "engine.message" and e.data.get("repeat"))
    assert armed.data["repeat"] == {"times": 10, "steps": basalt.ROUND_LABELS}
    done = next(e for e in events if e.type == "engine.message" and e.data.get("repeat_ended"))
    assert (done.data["done"], done.data["times"]) == (10, 10)
    # Nothing was asked of the person while it ran: by hand, the repeat, after.
    assert len([e for e in events if e.type == "decision.requested"]) == 8 + 1 + 1
    assert asked.endswith(basalt.PRIORITY) and game.repeat_by_seat == {}


async def test_repeat_stops_at_a_question_that_is_not_the_loops(tmp_path):
    """The engine's own safety net, asked in the middle of a round: never
    answered, handed to the person."""
    table = _Table()
    table.ask[14] = {
        "ok": True,
        "action_pending": True,
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "context": basalt.CONTEXT,
        "message": "Draw game because of infinite looping?",
    }
    game, stream, asked = await _repeat(tmp_path, table, 10)
    assert len(table.answers) == 14, "one round and half of the next, then nothing"
    assert asked.endswith("Draw game because of infinite looping?")
    assert _said(stream)[-1] == (
        "Repeated the Basalt Monolith loop 1 of 10 times — the game asked something the loop doesn't answer"
    )
    assert game.repeat_by_seat == {}


async def test_repeat_stops_when_the_engine_rejects_an_answer(tmp_path):
    table = _Table()
    table.reject.add(11)
    game, stream, asked = await _repeat(tmp_path, table, 10)
    assert len(table.answers) == 11
    assert asked.endswith(basalt.PAY), "the question it was turned away at is the person's"
    assert _said(stream)[-1] == (
        "Repeated the Basalt Monolith loop 0 of 10 times — the engine rejected Pay with Colorless ×3: not now"
    )


async def test_repeat_stops_when_another_seat_answers(tmp_path):
    """Every seat's answer reaches the watch through `XMageGame.answer`: a
    pilot passing priority over the untap is the end of "nothing between"."""
    table = _Table()
    game, stream, asked = await _repeat(tmp_path, table, 10, at={13: lambda game: game.loop_watch.answered("P2")})
    assert len(table.answers) == 13
    assert _said(stream)[-1] == "Repeated the Basalt Monolith loop 1 of 10 times — another seat acted"
    assert asked.endswith(basalt.ABILITY_MENU)


async def test_repeat_stops_at_the_next_turn(tmp_path):
    table = _Table()
    table.ask[12] = basalt.priority(12, context="T18 Precombat Main/Precombat Main (You-1) YOUR_MAIN")
    game, stream, asked = await _repeat(tmp_path, table, 10)
    assert len(table.answers) == 12
    assert _said(stream)[-1] == "Repeated the Basalt Monolith loop 1 of 10 times — the turn moved on"
    assert "T18" in asked


async def test_repeat_with_no_round_on_record_says_so_and_asks_again(tmp_path):
    """One round by hand is not a loop yet (and after a resume the watch
    starts afresh): the marker arms nothing, answers nothing, and the same
    question is asked again."""
    table = _Table()
    game, stream, asked = await _repeat(tmp_path, table, 10, by_hand=4)
    assert len(table.answers) == 4
    assert [e.data["text"] for e in stream.snapshot(0) if e.type == "engine.message"][-1].startswith(
        "Nothing to repeat here"
    )
    assert asked.endswith(basalt.PRIORITY) and game.repeat_by_seat == {}


async def test_stop_ends_a_running_repeat_and_says_how_far_it_got(tmp_path):
    """`Game.stop_repeat` (the Stop beside "Repeating…") drops the repeat
    between two of its answers: the next question is the person's."""
    from types import SimpleNamespace

    from fullpod_server.game import Game

    def app_game(game) -> Game:
        # The app's Game as far as `stop_repeat` reads it: the driver and its stream.
        return SimpleNamespace(driver=game, stream=game.stream)  # type: ignore[return-value]

    table = _Table()
    stopped: list = []
    game, stream, asked = await _repeat(
        tmp_path,
        table,
        10,
        at={17: lambda game: stopped.append(asyncio.ensure_future(Game.stop_repeat(app_game(game), HUMAN_SEAT)))},
    )
    assert await stopped[0] is True
    assert len(table.answers) <= 18, "at most the answer already on its way"
    assert _said(stream)[-1] == "Repeated the Basalt Monolith loop 2 of 10 times — you stopped it"
    assert game.repeat_by_seat == {}
    assert await Game.stop_repeat(app_game(game), HUMAN_SEAT) is False


# --- A round with a stack of its own, and no count to wait for (#99) ---

HOLD = "Pass — holding for the stack to resolve"


async def test_a_round_passed_with_the_stack_hold_is_offered_at_its_second_pass_and_repeats(tmp_path):
    """Report ffeb05e591 as it was played: Great Oak Guardian blinked, its two
    triggers auto-ordered, and "until the stack resolves" to let them go —
    seven answers and the hold's own pass a round. The hold used to wipe the
    round and its pass was never a step, so 23 rounds went by hand. Now the
    second round's last pass brings the banner and the offer together — no
    name in it has been picked more than twice — and "Repeat ×10" gives all
    eight answers again, the order and both passes among them."""
    table = _Table(shuffle_from=16, loop=guardian)
    game, stream, asked = await _repeat(
        tmp_path, table, 10, by_hand=14, hand=lambda result: guardian.by_hand(result, hold=True)
    )
    round_by_hand = guardian.ROUND_ARGS[:7] + [{"choice": "no", "held": True}]  # the last one is the hold's
    assert table.answers[:16] == round_by_hand * 2
    assert table.answers[16:] == [{**a, "held": True} for a in guardian.ROUND_ARGS_SHUFFLED * 10]
    events = stream.snapshot(0)
    said = [e for e in events if e.type in ("loop.detected", "loop.repeatable")]
    assert [(e.type, e.data) for e in said] == [
        ("loop.detected", {"key_label": "Great Oak Guardian", "repeats": 2}),
        ("loop.repeatable", {"steps": guardian.ROUND_LABELS}),
    ], "one banner for the loop: the ten rounds after it take every key past four and say nothing"
    banner = next(e for e in events if e.type == "engine.message" and e.data.get("loop"))
    assert banner.data["text"] == ("Looks like you've gone infinite — Great Oak Guardian 2 times with nothing between.")
    # It came with the sixteenth answer, the second round's last pass — the
    # hold's — before the seat was asked anything again.
    taken = [e for e in events if e.type == "decision.taken"]
    assert [e.data["label"] for e in taken[:16]] == (guardian.ROUND_LABELS[:6] + [HOLD, HOLD]) * 2
    assert taken[15].seq < said[0].seq < taken[16].seq and taken[16].data["label"] == "Repeat the loop ×10"
    assert [e.data["label"] for e in taken[17:]] == guardian.ROUND_LABELS * 10
    assert _said(stream) == [
        "Repeating the Great Oak Guardian loop ×10",
        "Repeated the Great Oak Guardian loop 10 times",
    ]
    # Nothing was asked of the person while it ran, the triggers' windows included.
    assert len([e for e in events if e.type == "decision.requested"]) == 14 + 1 + 1
    assert asked.endswith(guardian.PRIORITY) and game.repeat_by_seat == {} and game.pass_until_by_seat == {}


async def test_a_round_passed_by_hand_one_time_and_held_the_next_is_one_round(tmp_path):
    """The hold's passes are the same answers to the same windows as the
    passes by hand, so a person who holds only some of the time has still
    gone round the same way."""
    table = _Table(loop=guardian)
    held_from = guardian.ROUND  # the first round by hand, the second with the hold
    game, stream, asked = await _repeat(
        tmp_path,
        table,
        2,
        by_hand=8 + 7,
        hand=lambda result: guardian.by_hand(result, hold=len(table.answers) >= held_from),
    )
    assert len(table.answers) == 4 * guardian.ROUND
    assert _said(stream)[-1] == "Repeated the Great Oak Guardian loop 2 times"


async def test_a_hold_over_other_seats_turns_still_ends_the_run(tmp_path):
    """ "Pass until my turn" is the person leaving the loop, not a step of it:
    the round on record is gone, as after a take-back or an undo."""
    table = _Table()
    game, stream = _game(tmp_path)
    game.client = table
    seat = asyncio.create_task(human_loop(game, game.human_seats[0]))
    try:
        for _ in range(8):
            rid = await _asked(game)
            game.router.answer(rid, basalt.by_hand(table.question()), seat=HUMAN_SEAT)
            while rid in game.router.pending_for(HUMAN_SEAT):
                await asyncio.sleep(0)
        rid = await _asked(game)
        assert game.loop_watch.iteration(HUMAN_SEAT) is not None
        game.router.answer(rid, "__pass_until__:my_turn", seat=HUMAN_SEAT)
        while rid in game.router.pending_for(HUMAN_SEAT):
            await asyncio.sleep(0)
        await _asked(game)
        assert game.loop_watch.iteration(HUMAN_SEAT) is None
    finally:
        seat.cancel()
        await asyncio.gather(seat, return_exceptions=True)


# --- An undo rewinds the count (#138) ---


class _LandTurn:
    """A seat host at the start of turn 17 with Evolving Wilds in hand: every
    question is the same main-phase menu, every answer is taken, and an undo
    to the start of the turn goes through — so the menu after a rollback is
    the one before the land was played, as it is live (report 0480136cda)."""

    def __init__(self):
        self.calls: list[str] = []

    async def call(self, method: str, args: dict, timeout: float | None = None) -> dict:
        self.calls.append(method)
        if method == "next_decision":
            return {
                "ok": True,
                "action_pending": True,
                "action_type": "GAME_SELECT",
                "response_type": "select",
                "context": "T17 Precombat Main (You-1) YOUR_MAIN",
                "message": KIKI,
                "choices": [{"index": 0, "id": "w1", "name": "Evolving Wilds", "action": "play"}],
            }
        assert method in ("choose_action", "rollback"), method
        return {"success": True}


async def _play_the_turn(tmp_path, answers: list[str]):
    """Answer the seat's questions with `answers` through `human_loop`; the
    stream once the last is in."""
    game, stream = _game(tmp_path)
    game.client = table = _LandTurn()
    seat = asyncio.create_task(human_loop(game, game.human_seats[0]))
    try:
        for choice in answers:
            rid = await _asked(game)
            game.router.answer(rid, choice, seat=HUMAN_SEAT)
            while rid in game.router.pending_for(HUMAN_SEAT):
                await asyncio.sleep(0)
        await _asked(game)
    finally:
        seat.cancel()
        await asyncio.gather(seat, return_exceptions=True)
    return stream, table


def _loops(stream) -> list:
    return [e.data for e in stream.snapshot(0) if e.type == "loop.detected"]


async def test_a_land_replayed_across_undos_is_not_a_loop(tmp_path):
    """Play the land, undo to the start of the turn, five times over: only
    the last play is still in the game, so nothing has repeated."""
    stream, table = await _play_the_turn(tmp_path, ["0", "__undo__:0"] * 4 + ["0"])
    assert table.calls.count("rollback") == 4 and table.calls.count("choose_action") == 5
    assert _loops(stream) == []
    assert not any(e.data.get("loop") for e in stream.snapshot(0) if e.type == "engine.message")


async def test_without_the_undo_the_fourth_play_still_fires(tmp_path):
    stream, _ = await _play_the_turn(tmp_path, ["0"] * 4)
    assert _loops(stream) == [{"key_label": "Evolving Wilds", "repeats": 4}]


async def test_a_real_loop_after_an_undo_still_fires(tmp_path):
    """The undo throws away what came before it, not what comes after: four
    plays with nothing between, once the turn is rewound, are four."""
    stream, _ = await _play_the_turn(tmp_path, ["0", "0", "__undo__:0"] + ["0"] * 4)
    assert _loops(stream) == [{"key_label": "Evolving Wilds", "repeats": 4}]
