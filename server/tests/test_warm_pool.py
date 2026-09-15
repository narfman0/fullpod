"""Warm pool bookkeeping with fake spawners (no JVMs)."""

import asyncio
from pathlib import Path

from fullpod_server.xmage_launch import WarmPool


class FakeProc:
    def __init__(self):
        self.returncode = None


class FakeObs:
    def __init__(self, n):
        self.n = n
        self.proc = FakeProc()
        self.alive = True


async def _pool(tmp_path):
    pool = WarmPool("h", 1, tmp_path, {}, size=1)
    spawned = {"obs": 0, "bridge": 0}

    async def fake_obs():
        spawned["obs"] += 1
        await asyncio.sleep(0)
        return FakeObs(spawned["obs"])

    async def fake_bridge():
        spawned["bridge"] += 1
        await asyncio.sleep(0)
        return FakeObs(spawned["bridge"])

    pool.spawn_observer = fake_obs  # type: ignore[method-assign]
    pool.spawn_bridge = fake_bridge  # type: ignore[method-assign]
    return pool, spawned


async def test_acquire_uses_warm_and_refills(tmp_path: Path):
    pool, spawned = await _pool(tmp_path)
    pool.start()
    await asyncio.sleep(0.01)
    assert len(pool.observers) == 1 and len(pool.bridges) == 1 and spawned == {"obs": 1, "bridge": 1}
    obs = await pool.acquire_observer()
    assert obs.n == 1  # the pre-warmed one
    await asyncio.sleep(0.01)
    assert len(pool.observers) == 1 and spawned["obs"] == 2  # refilled behind it
    dead = pool.observers[0]
    dead.proc.returncode = 1  # a crashed warm process is skipped, not handed out
    dead.alive = False
    obs2 = await pool.acquire_observer()
    assert obs2.n == 3 and obs2 is not dead


async def test_empty_pool_spawns_on_demand(tmp_path: Path):
    pool, spawned = await _pool(tmp_path)
    assert pool.info()["cold_spawns"] == 0
    bridge = await pool.acquire_bridge()
    assert bridge.n == 1 and spawned["bridge"] == 1
    await asyncio.sleep(0.01)
    assert spawned["bridge"] == 2 and len(pool.bridges) == 1
    # Health: a cold spawn is what "the pool starved" means.
    info = pool.info()
    assert info["cold_spawns"] == 1 and info["last_cold_spawn"] is not None and info["bridges"] == 1


async def test_ai_bridges_are_pooled_separately(tmp_path: Path):
    pool = WarmPool("h", 1, tmp_path, {}, size=1)
    pool.ai_size = 2
    made = []

    async def fake_bridge(role="You"):
        made.append(role)
        await asyncio.sleep(0)
        return FakeObs(len(made))

    async def fake_obs():
        await asyncio.sleep(0)
        return FakeObs(0)

    pool.spawn_bridge = fake_bridge  # type: ignore[method-assign]
    pool.spawn_observer = fake_obs  # type: ignore[method-assign]
    pool.start()
    await asyncio.sleep(0.01)
    assert sorted(made) == ["AI", "AI", "You"] and len(pool.ai_bridges) == 2 and len(pool.bridges) == 1
    b = await pool.acquire_ai_bridge()
    await asyncio.sleep(0.01)
    assert b is not None and len(pool.ai_bridges) == 2 and made.count("AI") == 3


def test_llm_off_means_no_ai_bridges(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    pool = WarmPool("h", 1, tmp_path, {}, size=1)
    assert pool.ai_size == 0
    assert pool.ready is False  # nothing spawned yet
