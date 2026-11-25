"""What a seat looked at reaches its own log, once a look, and nobody else's
(#93, docs/board-ui.md "Revealed and looked-at cards").

The engine keeps a looked-at pile on every result it builds for the looking
seat until that seat's next answer that is not a driver pass, so the same
pile arrives on several consecutive results. `seat_loop.say_looks` says each
look once, as a `private` `engine.message`; `games.redact` and the review's
transcript keep it from everyone else."""

import asyncio

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.review import build_transcript
from fullpod_server.routes.games import redact
from fullpod_server.seat_loop import human_loop, say_looks
from fullpod_server.seats import HUMAN_SEAT, HumanSeat
from fullpod_server.xmage_game import XMageGame

KINNAN = {
    # The engine's window title as the seat sends it (pin/2026-11-25): the
    # source and its zone-change counter. The log line leaves the counter out.
    "name": "Kinnan, Bonder Prodigy [1]",
    "cards": [
        {"name": "Island", "id": "p11"},
        {"name": "Sol Ring", "id": "p12"},
        {"name": "Forest", "id": "p13"},
    ],
}
LINE = "You look at: Island, Sol Ring, Forest (Kinnan, Bonder Prodigy)"


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def call(self, cmd, args=None, timeout=None):
        self.calls.append((cmd, args or {}))
        return self.responses.pop(0)


def _game(tmp_path, client=None):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.client = client
    game.display = {"You-1": "You"}
    h = HumanSeat(seat=HUMAN_SEAT, user="You-1", dck=tmp_path / "x.dck", label="You")
    game.human_seats = [h]
    return game, stream, h


def _window(seq: int, **extra) -> dict:
    """An empty priority window: the driver passes it itself (`HELD_PASS`)."""
    return {
        "ok": True,
        "action_pending": True,
        "action_type": "GAME_SELECT",
        "response_type": "boolean",
        "message": "Play instants and activated abilities",
        "context": "T1 Precombat Main/Precombat Main (You-1) YOUR_MAIN",
        "board": [{"name": "You-1", "is_you": True, "life": 40}],
        "game_seq": seq,
        **extra,
    }


def _ask(seq: int, **extra) -> dict:
    return {
        "ok": True,
        "action_pending": True,
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "message": "Pay {1}?",
        "context": "T1 Precombat Main/Precombat Main (You-1) YOUR_MAIN",
        "board": [{"name": "You-1", "is_you": True, "life": 40}],
        "game_seq": seq,
        **extra,
    }


def _looks(stream) -> list:
    return [e for e in stream.snapshot(0) if e.type == "engine.message" and e.data.get("private")]


async def _answer_each(game, times: int) -> None:
    done: set[str] = set()
    for _ in range(2000):
        if len(done) == times:
            return
        for rid in game.router.pending_for(HUMAN_SEAT):
            if rid not in done:
                done.add(rid)
                game.router.answer(rid, "yes", seat=HUMAN_SEAT)
        await asyncio.sleep(0.005)
    raise AssertionError(f"asked {len(done)} of {times} questions")


async def test_a_pile_that_stays_is_said_once_and_a_new_look_is_said_again(tmp_path):
    ok = {"ok": True, "success": True}
    over = {"ok": True, "action_pending": False, "game_over": True, "winner": "You-1"}
    client = FakeClient(
        [
            _window(3, looked_at=[KINNAN]),  # the look that asked nothing: first seen at the next window
            ok,  # the driver's own pass: the engine keeps the pile
            _window(4, looked_at=[KINNAN]),  # the same pile, a second result
            ok,
            _ask(5, looked_at=[KINNAN]),  # and a third, on a question the person answers
            ok,
            _ask(6),  # the answer dropped it
            ok,
            _ask(7, looked_at=[KINNAN]),  # the same cards looked at again: a new look
            ok,
            _ask(8, looked_at=[KINNAN]),  # and again straight after an answer, no pile-less result between
            ok,
            over,
        ]
    )
    game, stream, h = _game(tmp_path, client)
    result, _ = await asyncio.gather(human_loop(game, h), _answer_each(game, 4))
    assert result["game_over"]
    assert [a for c, a in client.calls if c == "choose_action"][:2] == [
        {"game_id": tmp_path.name, "seat": HUMAN_SEAT, "choice": "no", "held": True}
    ] * 2
    events = stream.snapshot(0)
    said = _looks(stream)
    assert [e.data["text"] for e in said] == [LINE] * 3
    assert all(e.seat == HUMAN_SEAT and e.data["private"] is True for e in said)
    # Said once per look: the first before the first board, the second and
    # third only after the questions whose answers ended the look before.
    asked = [e.seq for e in events if e.type == "decision.requested"]
    assert len(asked) == 4
    assert said[0].seq < asked[0] and asked[1] < said[1].seq < asked[2] < said[2].seq < asked[3]
    # The tray's source: the pile rides on the seat's boards. The board never
    # changes here, so the stream's gate appends one only when the piles do —
    # the pile arriving, leaving at the answer, and the new look arriving.
    piles = [e.data.get("looked_at") for e in events if e.type == "board.state"]
    assert piles == [[KINNAN], None, [KINNAN]]


async def test_two_looks_before_one_window_are_two_lines_and_a_rejected_answer_ends_none(tmp_path):
    game, stream, h = _game(tmp_path)
    top = {"name": "Scry", "cards": [{"name": "Island", "id": "p11"}]}
    await say_looks(game, h, {"looked_at": [top, top]})
    assert [e.data["text"] for e in _looks(stream)] == ["You look at: Island (Scry)"] * 2
    await say_looks(game, h, {"looked_at": [top, top, KINNAN]})
    assert [e.data["text"] for e in _looks(stream)][2:] == [LINE], "only the pile that is new"
    # The engine refused an answer: its piles are the same looks still.
    game.client = FakeClient([{"ok": True, "success": False, "error": "nope"}])
    await game.answer(h, {"choice": "yes"})
    await say_looks(game, h, {"looked_at": [top, top, KINNAN]})
    assert len(_looks(stream)) == 3
    # A pile with no cards says nothing; a result with none forgets them all.
    await say_looks(game, h, {"looked_at": [{"name": "Scry", "cards": []}]})
    await say_looks(game, h, {})
    assert len(_looks(stream)) == 3 and h.looks_said == []


def test_nobody_else_reads_another_seats_look(tmp_path):
    """The line names cards in a library. `games.redact` is what keeps it
    private — on the socket and the REST reads alike — not the client's log
    filter."""
    humans = [HUMAN_SEAT, "P2"]
    look = {"type": "engine.message", "seat": HUMAN_SEAT, "data": {"text": LINE, "private": True}}
    assert redact(look, HUMAN_SEAT, humans) == look, "the seat that looked reads its own"
    assert redact(look, "P2", humans) is None, "the other human is not told"
    assert redact(look, None, humans) is None, "nor is a spectator"
    # The pile on the looking seat's board goes the same way.
    board = {"type": "board.state", "seat": HUMAN_SEAT, "data": {"board": [], "game_seq": 1, "looked_at": [KINNAN]}}
    assert "looked_at" in redact(board, HUMAN_SEAT, humans)["data"]
    assert "looked_at" not in redact(board, "P2", humans)["data"]
    assert "looked_at" not in redact(board, None, humans)["data"]


def test_a_review_of_another_seat_leaves_the_look_out():
    events = [
        {"seq": 0, "type": "game.created", "data": {"human_seats": [HUMAN_SEAT, "P2"], "players": [HUMAN_SEAT, "P2"]}},
        {"seq": 1, "type": "engine.message", "data": {"text": "— Turn 1 (You) —"}},
        {"seq": 2, "type": "engine.message", "seat": HUMAN_SEAT, "data": {"text": LINE, "private": True}},
    ]
    assert LINE in build_transcript(events, HUMAN_SEAT)
    assert "Sol Ring" not in build_transcript(events, "P2")
