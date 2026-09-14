"""Tests for the event stream (append-only log + persistence + fanout)."""

import asyncio

import pytest

from fullpod_server.events import EventStream


async def test_append_assigns_monotonic_seq(tmp_path):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    e0 = await stream.append("game.created", {"players": 2})
    e1 = await stream.append("decision.requested", {"options": ["a"]}, seat="human")
    assert (e0.seq, e1.seq) == (0, 1)
    assert e1.seat == "human"


async def test_persistence_round_trip(tmp_path):
    path = tmp_path / "events.jsonl"
    stream = EventStream(jsonl_path=path)
    await stream.append("game.created", {"players": 2})
    await stream.append("engine.message", {"text": "Turn 1"})

    loaded = EventStream.load(path)
    assert [e.type for e in loaded.snapshot()] == ["game.created", "engine.message"]
    assert loaded.snapshot()[1].data == {"text": "Turn 1"}
    # appends continue from the right seq
    e = await loaded.append("game.finished", {})
    assert e.seq == 2


async def test_subscribe_replays_backlog_then_streams_live(tmp_path):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    await stream.append("a", {})
    await stream.append("b", {})

    received: list[str] = []
    got_backlog = asyncio.Event()

    async def consume():
        async for event in stream.subscribe():
            received.append(event.type)
            if len(received) == 2:
                got_backlog.set()
            if len(received) == 3:
                return

    task = asyncio.create_task(consume())
    await asyncio.wait_for(got_backlog.wait(), timeout=2)
    await stream.append("c", {})
    await asyncio.wait_for(task, timeout=2)
    assert received == ["a", "b", "c"]


async def test_no_event_lost_between_snapshot_and_live(tmp_path):
    """Appends racing subscribe() must never produce a gap or duplicate."""
    stream = EventStream(jsonl_path=None)
    for i in range(5):
        await stream.append(f"e{i}", {})

    seen: list[int] = []

    async def consume():
        async for event in stream.subscribe():
            seen.append(event.seq)
            if len(seen) == 25:
                return

    task = asyncio.create_task(consume())
    for i in range(5, 25):
        await stream.append(f"e{i}", {})
        await asyncio.sleep(0)
    await asyncio.wait_for(task, timeout=2)
    assert seen == list(range(25))


async def test_since_seq_catchup(tmp_path):
    stream = EventStream(jsonl_path=None)
    for i in range(4):
        await stream.append(f"e{i}", {})
    assert [e.seq for e in stream.snapshot(since_seq=2)] == [2, 3]

    collected = []

    async def consume():
        async for event in stream.subscribe(since_seq=3):
            collected.append(event.seq)
            return

    await asyncio.wait_for(asyncio.create_task(consume()), timeout=2)
    assert collected == [3]


@pytest.mark.parametrize("n", [50])
async def test_concurrent_appends_keep_order(n):
    stream = EventStream()
    await asyncio.gather(*(stream.append("e", {"i": i}) for i in range(n)))
    seqs = [e.seq for e in stream.snapshot()]
    assert seqs == list(range(n))
