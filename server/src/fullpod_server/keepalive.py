"""Hold the box up while a game is live (docs/deploy-fly.md "Idle → $0").

Fly stops the one machine whenever its proxy sees zero connections
(`auto_stop_machines = "stop"`, `min_machines_running = 0`). The design used
to lean on the board's websocket for that, and a phone going dark mid-game
ended a game that could not be parked (2026-09-19; a free-practice game
against XMage's CPU is never resumable). So the server keeps the box alive
itself: while any game is running it holds a websocket open to its own
public host — out to the platform's edge and back in through the proxy, so
the proxy counts it as load — and drops it when the last game ends, so an
idle box still stops to $0. The route is gated by a secret this process
minted at boot: nobody else gets to hold the box up.

The last game ending does not drop it at once: the box is held for a grace
period (`FULLPOD_KEEPALIVE_GRACE_S`, 3 minutes), because the next game
usually follows the last one — a rematch, the second table of the evening
— and a cold boot between them is the wait this exists to avoid.

On by itself when `FULLPOD_PUBLIC_URL` is an https URL (a proxy in front);
off for `make server` and tests; `FULLPOD_KEEPALIVE_URL` overrides
(docs/configuration.md).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from fullpod_server.oplog import log_event

logger = logging.getLogger("fullpod_server.keepalive")

# Redial while games run: a dropped connection is retried on this ladder.
BACKOFF_S = (1.0, 2.0, 5.0, 15.0, 30.0)


def keepalive_grace_s() -> float:
    """How long the box is held after the last game ends."""
    return float(os.environ.get("FULLPOD_KEEPALIVE_GRACE_S", "180"))


def keepalive_url() -> str:
    """The websocket the app dials to hold its own box up, or "" for off.

    `FULLPOD_KEEPALIVE_URL` when set (anything but an empty string; a `ws://`
    URL for a local test against a proxy); otherwise derived from
    `FULLPOD_PUBLIC_URL` when that is https — a public https URL means a
    proxy in front, which is the thing that stops idle machines."""
    explicit = os.environ.get("FULLPOD_KEEPALIVE_URL")
    if explicit is not None:
        return explicit.strip()
    public = os.environ.get("FULLPOD_PUBLIC_URL", "").strip()
    parts = urlsplit(public)
    if parts.scheme != "https" or not parts.netloc:
        return ""
    return f"wss://{parts.netloc}/ws/keepalive"


def _dial(url: str):
    from websockets.asyncio.client import connect

    return connect(url)


@dataclass
class Keepalive:
    """`tick(live)` every ops pass with the number of running games: the
    connection is held while it is positive and released once it has been
    zero for `grace_s`. `dial` is the websockets `connect` (an async context
    manager whose value has `wait_closed()`); tests hand in a fake, and a
    `now` of their own."""

    url: str
    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    dial: Callable = _dial
    grace_s: float = 0.0
    _task: asyncio.Task | None = field(default=None, init=False, repr=False)
    _open: bool = field(default=False, init=False)
    # When the count last went to zero while held; None while games run.
    _idle_since: float | None = field(default=None, init=False)

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    @property
    def held(self) -> bool:
        """The connection is open right now (not merely being redialed)."""
        return self._open

    @property
    def holding(self) -> bool:
        """Games are running and the connection is held or being redialed."""
        return self._task is not None and not self._task.done()

    async def tick(self, live: int, now: float | None = None) -> None:
        if not self.enabled:
            return
        if live > 0:
            self._idle_since = None
            if not self.holding:
                self._task = asyncio.create_task(self._hold(), name="keepalive")
            return
        if not self.holding:
            return
        now = time.monotonic() if now is None else now
        if self._idle_since is None:
            self._idle_since = now
        if now - self._idle_since >= self.grace_s:
            await self.release()

    async def release(self) -> None:
        """Let the box idle: the grace after the last game ran out, or the
        lifespan is shutting down."""
        self._idle_since = None
        task, self._task = self._task, None
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(BaseException):
            await task
        log_event(logger, "keepalive.released", grace_s=self.grace_s)

    async def _hold(self) -> None:
        drops = 0
        while True:
            try:
                async with self.dial(f"{self.url}?token={self.token}") as ws:
                    self._open = True
                    log_event(logger, "keepalive.held", url=self.url, redials=drops)
                    drops = 0
                    await ws.wait_closed()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # The first failure of a streak is worth a line (the public
                # host is wrong, or the proxy is refusing); the rest are the
                # same fact, and a box that is coming up says so once.
                if drops == 0:
                    log_event(logger, "keepalive.dropped", logging.WARNING, url=self.url, error=repr(exc))
            finally:
                self._open = False
            await asyncio.sleep(BACKOFF_S[min(drops, len(BACKOFF_S) - 1)])
            drops += 1
