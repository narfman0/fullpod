"""Undo at a table with other people asks them first (docs/game-runtime.md
"Undo"): every other human still in gets a confirm through the router; all
must allow; the first deny cancels it and says who. Against AI alone nobody
is asked."""

import asyncio

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.seat_loop import UNDO_ALLOW, UNDO_DENY, table_allows_undo
from fullpod_server.seats import HUMAN_SEAT, HumanSeat
from fullpod_server.xmage_game import XMageGame


def _game(tmp_path, guests: int):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.human_seats = [HumanSeat(seat=HUMAN_SEAT, user="You-1", dck=tmp_path / "a.dck", label="Jon")]
    for i in range(guests):
        game.human_seats.append(
            HumanSeat(seat=f"P{i + 2}", user=f"P{i + 2}-1", dck=tmp_path / "b.dck", label=f"Guest {i + 2}")
        )
    return game, stream


async def _asked(stream, n: int):
    """The consent questions, once the task has posted them (the stream writes through a thread)."""
    for _ in range(200):
        asked = [e for e in stream.snapshot(0) if e.type == "decision.requested"]
        if len(asked) >= n:
            return asked
        await asyncio.sleep(0.01)
    raise AssertionError("consent questions never asked")


async def test_alone_at_the_table_nobody_is_asked(tmp_path):
    game, stream = _game(tmp_path, guests=0)
    assert await table_allows_undo(game, game.human_seats[0], 0) is True
    assert stream.snapshot(0) == []


async def test_every_other_human_is_asked_and_all_must_allow(tmp_path):
    game, stream = _game(tmp_path, guests=2)
    host = game.human_seats[0]
    task = asyncio.create_task(table_allows_undo(game, host, 1))
    asked = await _asked(stream, 2)
    assert sorted(e.seat for e in asked) == ["P2", "P3"]
    assert "Jon wants to undo to the start of last turn" in asked[0].data["message"]
    assert [o["id"] for o in asked[0].data["options"]] == [UNDO_ALLOW, UNDO_DENY]
    assert asked[0].data["undo_request"] is True and asked[0].data["kind"] == "confirm"
    requested = [e for e in stream.snapshot(0) if e.type == "undo.requested"]
    assert requested and requested[0].data == {"by": "Jon", "turns": 1, "where": "the start of last turn"}
    for e in asked:
        assert game.router.answer(e.data["request_id"], UNDO_ALLOW, seat=e.seat)
    assert await task is True
    assert [e.type for e in stream.snapshot(0)][-1] == "undo.allowed"


async def test_one_deny_cancels_and_names_who(tmp_path):
    game, stream = _game(tmp_path, guests=2)
    game.out_seats.add("P3")  # out of the game: not asked
    task = asyncio.create_task(table_allows_undo(game, game.human_seats[0], 0))
    asked = await _asked(stream, 1)
    assert [e.seat for e in asked] == ["P2"]
    assert game.router.answer(asked[0].data["request_id"], UNDO_DENY, seat="P2")
    assert await task is False
    types = [e.type for e in stream.snapshot(0)]
    assert "undo.denied" in types and "undo.allowed" not in types
    denied = next(e for e in stream.snapshot(0) if e.type == "undo.denied")
    assert denied.data["denied_by"] == ["Guest 2"]
    assert any(e.type == "engine.message" and e.data["text"] == "Undo denied by Guest 2" for e in stream.snapshot(0))


async def test_a_dropped_or_skipped_seat_denies(tmp_path):
    """#123: the disconnect grace and the host's Skip answer with the
    router's safe default, and undo consent's is Deny — never the first
    option, Allow — so nobody's veto is spent for them."""
    game, stream = _game(tmp_path, guests=1)
    task = asyncio.create_task(table_allows_undo(game, game.human_seats[0], 0))
    asked = await _asked(stream, 1)
    rid = asked[0].data["request_id"]
    assert game.router.safe_default(rid) == UNDO_DENY
    assert game.router.answer(rid, game.router.safe_default(rid), seat="P2")
    assert await task is False
    assert any(e.type == "undo.denied" for e in stream.snapshot(0))


async def test_pending_for_counts_only_requests_asked_long_enough_ago():
    """What a Skip may answer: the seat's requests asked at least `idle_for`
    seconds ago (#123); without it, every pending one (the disconnect grace)."""
    from fullpod_server.decisions import DecisionOption

    router = DecisionRouter(stream=EventStream())
    task = asyncio.create_task(router.ask("P2", "Block?", [DecisionOption("no", "No blocks")]))
    for _ in range(100):
        if router.pending_for("P2"):
            break
        await asyncio.sleep(0.01)
    [rid] = router.pending_for("P2")
    assert router.pending_for("P2", idle_for=60) == []
    await asyncio.sleep(0.05)
    assert router.pending_for("P2", idle_for=0.05) == [rid]
    assert router.answer(rid, "no", seat="P2")
    assert await task == "no"
