"""A read whose answer is the same for every caller, made once and shared
for a few seconds (#132): the Spectate lists and the people search each
walk a collection that grows with the box (every public game, every
account), so no request pays for that walk itself. The walk runs in a
thread, one at a time per key; callers that arrive while it runs wait for
its answer instead of starting their own."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any


async def shared_read(owner: Any, key: str, ttl_s: float, make: Callable[[], Any], version: Any = None) -> Any:
    """`make()` (in a thread), or what it returned less than `ttl_s` ago for
    this `owner` (the app's `Services`), `key` and `version` — a new version
    (what the answer is made from changed) is a miss. One answer is kept per
    key. The answer is shared: a caller copies before it changes anything."""
    state = owner.__dict__.setdefault("_shared_reads", {})

    def fresh():
        hit = state.get(key)
        return hit is not None and hit[0] > time.monotonic() and hit[1] == version

    if fresh():
        return state[key][2]
    locks = owner.__dict__.setdefault("_shared_read_locks", {})
    loop = asyncio.get_running_loop()
    lock = locks.get(key)
    if lock is None or lock[0] is not loop:
        lock = locks[key] = (loop, asyncio.Lock())
    async with lock[1]:
        if fresh():
            return state[key][2]
        value = await asyncio.to_thread(make)
        state[key] = (time.monotonic() + ttl_s, version, value)
        return value
