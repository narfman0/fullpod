"""The event stream — Full Pod's spine.

Every user-visible feature (game log, animations, undo bookkeeping, replays)
hangs off one append-only sequence of events per game. Events are:
  - appended exactly once, in order, with a monotonically increasing seq
  - persisted as JSONL so a game can be replayed or audited after the fact
  - fanned out live to any number of subscribers (websocket sessions)

Design rule from the plan: never build features against mutable board state;
render everything from this stream.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    """One immutable game event."""

    seq: int
    ts: float
    type: str
    data: dict
    seat: str | None = None

    def to_dict(self) -> dict:
        out: dict = {"seq": self.seq, "ts": self.ts, "type": self.type, "data": self.data}
        if self.seat is not None:
            out["seat"] = self.seat
        return out


@dataclass
class EventStream:
    """Append-only event log with JSONL persistence and live fanout."""

    jsonl_path: Path | None = None
    # Optional rewrite applied to every event's data before it is stored (the
    # XMage driver uses it to replace engine usernames with display names, so
    # nothing downstream — client, replay, history — ever sees `AI1-2d59…`).
    rewrite: Callable[[str, dict], dict] | None = None
    _events: list[Event] = field(default_factory=list)
    _subscribers: list[asyncio.Queue] = field(default_factory=list)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def append(self, type: str, data: dict, seat: str | None = None) -> Event:
        """Append one event; persists and notifies subscribers before returning."""
        if self.rewrite is not None:
            data = self.rewrite(type, data)
        async with self._lock:
            event = Event(seq=len(self._events), ts=time.time(), type=type, data=data, seat=seat)
            self._events.append(event)
            if type in ("game.created", "game.finished", "error"):
                logger.info("%s %s", type, json.dumps(data, separators=(",", ":"))[:600])
            if self.jsonl_path is not None:
                line = json.dumps(event.to_dict(), separators=(",", ":")) + "\n"
                await asyncio.to_thread(self._append_line, line)
            for queue in self._subscribers:
                queue.put_nowait(event)
            return event

    def _append_line(self, line: str) -> None:
        with open(self.jsonl_path, "a") as f:
            f.write(line)

    def snapshot(self, since_seq: int = 0) -> list[Event]:
        """Events with seq >= since_seq, for catch-up on (re)connect."""
        return self._events[since_seq:]

    async def subscribe(self, since_seq: int = 0) -> AsyncIterator[Event]:
        """Yield past events from since_seq, then live events as they arrive.

        The subscription queue is registered before the snapshot is taken (both
        under the append lock), so no event can fall between snapshot and live.
        """
        queue: asyncio.Queue[Event] = asyncio.Queue()
        async with self._lock:
            backlog = self._events[since_seq:]
            self._subscribers.append(queue)
        try:
            for event in backlog:
                yield event
            while True:
                yield await queue.get()
        finally:
            self._subscribers.remove(queue)

    @staticmethod
    def load(jsonl_path: Path) -> EventStream:
        """Rebuild a stream from its JSONL file (replay/restart)."""
        stream = EventStream(jsonl_path=jsonl_path)
        if jsonl_path.exists():
            with open(jsonl_path) as f:
                for line in f:
                    raw = json.loads(line)
                    stream._events.append(
                        Event(
                            seq=raw["seq"],
                            ts=raw["ts"],
                            type=raw["type"],
                            data=raw["data"],
                            seat=raw.get("seat"),
                        )
                    )
        return stream
