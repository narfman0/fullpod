"""The keepalive that holds the box up while a game is live
(docs/deploy-fly.md "Idle → $0", `keepalive.py`): what the loop does with the
number of running games, against a fake dialer; and the route's gate."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time

import pytest
from helpers import make_app, sign_in
from starlette.testclient import TestClient
from websockets.exceptions import ConnectionClosed

from fullpod_server import keepalive as ka
from fullpod_server.keepalive import Keepalive, keepalive_url


class FakeSocket:
    def __init__(self) -> None:
        self.closed = asyncio.Event()

    async def wait_closed(self) -> None:
        await self.closed.wait()


class FakeDialer:
    """Records every dial; `fail_next` makes the next dial raise; `drop()`
    closes the connection currently held, as a proxy would."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.sockets: list[FakeSocket] = []
        self.fail_next = 0

    def __call__(self, url: str):
        return self._session(url)

    @contextlib.asynccontextmanager
    async def _session(self, url: str):
        self.urls.append(url)
        if self.fail_next:
            self.fail_next -= 1
            raise OSError("connection refused")
        sock = FakeSocket()
        self.sockets.append(sock)
        try:
            yield sock
        finally:
            sock.closed.set()

    def drop(self) -> None:
        self.sockets[-1].closed.set()


async def _until(pred, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > deadline:
            raise AssertionError("condition never met")
        await asyncio.sleep(0.01)


def test_url_derives_from_a_public_https_url_only(monkeypatch):
    monkeypatch.delenv("FULLPOD_KEEPALIVE_URL", raising=False)
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://fullpod-dev.fly.dev")
    assert keepalive_url() == "wss://fullpod-dev.fly.dev/ws/keepalive"
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "http://localhost:8484")  # make server: no proxy
    assert keepalive_url() == ""
    monkeypatch.delenv("FULLPOD_PUBLIC_URL")
    assert keepalive_url() == ""
    monkeypatch.setenv("FULLPOD_KEEPALIVE_URL", "ws://127.0.0.1:9/ws/keepalive")
    assert keepalive_url() == "ws://127.0.0.1:9/ws/keepalive"
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://fullpod-dev.fly.dev")
    monkeypatch.setenv("FULLPOD_KEEPALIVE_URL", "")  # explicit off beats the derivation
    assert keepalive_url() == ""


@pytest.mark.asyncio
async def test_held_while_games_run_and_released_after_the_last(monkeypatch):
    monkeypatch.setattr(ka, "BACKOFF_S", (0.01,))
    dialer = FakeDialer()
    k = Keepalive(url="wss://box/ws/keepalive", token="s3cret", dial=dialer)
    assert k.enabled and not k.holding
    await k.tick(0)
    assert not k.holding and dialer.urls == []
    await k.tick(1)
    await _until(lambda: k.held)
    assert dialer.urls == ["wss://box/ws/keepalive?token=s3cret"]
    await k.tick(3)  # more games: the same connection
    await asyncio.sleep(0.05)
    assert len(dialer.urls) == 1 and k.held
    # The proxy drops it: redialed, still holding.
    dialer.drop()
    await _until(lambda: len(dialer.urls) == 2 and k.held)
    assert k.holding
    # The last game ends (no grace here): released, the socket closed,
    # nothing redials.
    await k.tick(0)
    assert not k.holding and not k.held and dialer.sockets[-1].closed.is_set()
    await asyncio.sleep(0.05)
    assert len(dialer.urls) == 2
    # A new game: held again.
    await k.tick(1)
    await _until(lambda: k.held)
    assert len(dialer.urls) == 3
    await k.release()
    assert not k.holding


@pytest.mark.asyncio
async def test_grace_after_the_last_game(monkeypatch):
    """The last game ending starts a grace period; a game starting inside it
    keeps the box held and the clock starts over next time."""
    monkeypatch.setattr(ka, "BACKOFF_S", (0.01,))
    dialer = FakeDialer()
    k = Keepalive(url="wss://box/ws/keepalive", dial=dialer, grace_s=180)
    t = 1000.0
    await k.tick(1, now=t)
    await _until(lambda: k.held)
    await k.tick(0, now=t + 1)  # the last game ends: held, the clock starts
    await k.tick(0, now=t + 100)
    assert k.holding and k.held and len(dialer.urls) == 1
    await k.tick(1, now=t + 120)  # a rematch inside the grace: same connection
    await k.tick(0, now=t + 130)  # ends again: a fresh clock, not the old one
    await k.tick(0, now=t + 300)
    assert k.holding and len(dialer.urls) == 1
    await k.tick(0, now=t + 130 + 180)  # the grace runs out
    assert not k.holding and dialer.sockets[-1].closed.is_set()
    await k.tick(0, now=t + 1000)  # idle stays idle
    assert not k.holding and len(dialer.urls) == 1
    # The lifespan's shutdown releases inside the grace too.
    await k.tick(1, now=t + 2000)
    await _until(lambda: k.held)
    await k.tick(0, now=t + 2001)
    await k.release()
    assert not k.holding
    await k.tick(0, now=t + 2002)
    assert not k.holding


def test_grace_from_the_environment(monkeypatch):
    from fullpod_server.keepalive import keepalive_grace_s

    monkeypatch.delenv("FULLPOD_KEEPALIVE_GRACE_S", raising=False)
    assert keepalive_grace_s() == 180
    monkeypatch.setenv("FULLPOD_KEEPALIVE_GRACE_S", "0")
    assert keepalive_grace_s() == 0


@pytest.mark.asyncio
async def test_a_refused_dial_is_retried_while_games_run(monkeypatch):
    monkeypatch.setattr(ka, "BACKOFF_S", (0.01,))
    dialer = FakeDialer()
    dialer.fail_next = 2
    k = Keepalive(url="wss://box/ws/keepalive", dial=dialer)
    await k.tick(1)
    await _until(lambda: k.held)
    assert len(dialer.urls) == 3 and k.holding
    await k.release()


@pytest.mark.asyncio
async def test_off_without_a_url():
    dialer = FakeDialer()
    k = Keepalive(url="", dial=dialer)
    assert not k.enabled
    await k.tick(5)
    assert not k.holding and dialer.urls == []


def test_route_holds_for_this_process_only(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app()) as client:
        token = client.app.state.services.keepalive.token
        assert token
        # No token / a wrong one: accepted then closed 4403 (docs/game-runtime.md
        # "Refusals carry a close code"), and nothing was held.
        for q in ("", "?token=nope"):
            with client.websocket_connect(f"/ws/keepalive{q}") as ws, pytest.raises(Exception) as err:
                ws.receive_text()
            assert "4403" in str(err.value) or getattr(err.value, "code", None) == 4403
        # The process's own token: held open, closed by the caller.
        with client.websocket_connect(f"/ws/keepalive?token={token}") as ws:
            ws.send_text(json.dumps({"type": "ping"}))
            assert json.loads(ws.receive_text()) == {"type": "pong"}


def test_ops_loop_holds_while_a_game_runs(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.ops.OPS_INTERVAL_S", 0.02)
    monkeypatch.setattr("fullpod_server.ops.DIGEST_HOUR", "")
    monkeypatch.setattr(ka, "BACKOFF_S", (0.01,))
    dialer = FakeDialer()
    app = make_app()
    svc = app.state.services
    svc.keepalive = Keepalive(url="wss://box/ws/keepalive", dial=dialer)
    with TestClient(app) as client:
        sign_in(client)
        time.sleep(0.1)
        assert dialer.urls == []  # nothing running: nothing held
        gid = client.post("/api/games", json={}).json()["game_id"]
        deadline = time.time() + 3
        while time.time() < deadline and not dialer.urls:
            time.sleep(0.02)
        assert dialer.urls, "a running game never held the box up"
        client.delete(f"/api/games/{gid}")
        deadline = time.time() + 3
        while time.time() < deadline and not dialer.sockets[-1].closed.is_set():
            time.sleep(0.02)
        assert dialer.sockets[-1].closed.is_set(), "the last game ending never released it"
    assert not svc.keepalive.holding  # the lifespan's shutdown releases it too


def test_connection_closed_is_a_drop_not_a_crash(monkeypatch):
    """The real dialer's wait_closed can raise; a raise is a drop."""
    monkeypatch.setattr(ka, "BACKOFF_S", (0.01,))

    class Raising(FakeDialer):
        @contextlib.asynccontextmanager
        async def _session(self, url: str):
            self.urls.append(url)
            sock = FakeSocket()
            self.sockets.append(sock)
            if len(self.urls) == 1:
                raise ConnectionClosed(None, None)
            yield sock

    async def run():
        dialer = Raising()
        k = Keepalive(url="wss://box/ws/keepalive", dial=dialer)
        await k.tick(1)
        await _until(lambda: k.held)
        assert len(dialer.urls) == 2
        await k.release()

    asyncio.run(run())
