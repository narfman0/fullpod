"""The event stream — Full Pod's spine.

Every user-visible feature (game log, animations, undo bookkeeping, replays)
hangs off one append-only sequence of events per game. Events are:
  - appended exactly once, in order, with a monotonically increasing seq
  - persisted as JSONL so a game can be replayed or audited after the fact
  - fanned out live to any number of subscribers (websocket sessions)

Design rule from the plan: never build features against mutable board state;
render everything from this stream.

A `board.state` is stored as a changeset against the same seat's previous
board (`board_delta`, #76): the stream holds each seat's current board,
which it diffs against and checks every delta on, and nothing else.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from fullpod_server import board_delta
from fullpod_server.oplog import log_event
from fullpod_server.prom import counters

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
    # Awaited after an event is persisted and fanned out, outside the append
    # lock: the registry's hook that rewrites the game's `games` index row on
    # the lifecycle events (`games_index.INDEXED_EVENTS`).
    on_event: Callable[[Event], Awaitable[None]] | None = None
    _events: list[Event] = field(default_factory=list)
    # Each seat's current board (`board_delta.chain_of`), as a reader folds
    # it, and the piles that rode on its last board.state: what the next
    # one is diffed against and compared with.
    _boards: dict[str, list] = field(default_factory=dict)
    _piles: dict[str, tuple] = field(default_factory=dict)
    _subscribers: list[asyncio.Queue] = field(default_factory=list)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # What readers derive from the stream and keep beside it, extended as it
    # grows (`routes.games.info_fold`): never persisted, never compared.
    derived: dict = field(default_factory=dict, compare=False, repr=False)

    @property
    def game_id(self) -> str | None:
        return self.jsonl_path.parent.name if self.jsonl_path is not None else None

    @property
    def last_ts(self) -> float | None:
        return self._events[-1].ts if self._events else None

    @property
    def last_seq(self) -> int:
        """The newest event's seq, -1 while the stream is empty: where the
        record stood at a moment (a socket's hello says it, so a client can
        tell what was already there from what happened while it watched)."""
        return self._events[-1].seq if self._events else -1

    def _log(self, event: Event) -> None:
        """The server log's view of the stream: lifecycle and errors only, with
        the game id, so `fly logs` alone tells a game's story."""
        t, data = event.type, event.data
        if t == "game.created":
            log_event(
                logger, "game.created", game_id=self.game_id, players=data.get("players"), owner=data.get("owner")
            )
        elif t == "engine.message" and "setup_seconds" in data:
            log_event(logger, "game.ready", game_id=self.game_id, setup_seconds=data["setup_seconds"])
        elif t == "game.finished":
            first = self._events[0].ts if self._events else event.ts
            log_event(
                logger,
                "game.aborted" if data.get("aborted") else "game.finished",
                game_id=self.game_id,
                result=data.get("result"),
                seconds=round(event.ts - first, 1),
                seq=event.seq,
            )
        elif t == "error":
            log_event(
                logger,
                "game.error",
                logging.WARNING,
                game_id=self.game_id,
                seat=event.seat,
                message=data.get("message"),
            )

    async def append(self, type: str, data: dict, seat: str | None = None) -> Event:
        """Append one event; persists and notifies subscribers before returning.
        A board.state with a full `board` is stored as its delta (`board_delta.encode`)."""
        event = await self._append(type, data, seat, skip_same=False)
        assert event is not None
        return event

    async def append_board(self, data: dict, seat: str | None) -> Event | None:
        """A board.state for `seat`, or nothing when it says nothing new: an
        unchanged board (an empty delta) with the same revealed and
        looked-at piles, the same combat and no `moves` is not appended (`seat_loop.emit_board`)."""
        return await self._append("board.state", data, seat, skip_same=True)

    async def _append(self, type: str, data: dict, seat: str | None, skip_same: bool) -> Event | None:
        if self.rewrite is not None:
            data = self.rewrite(type, data)
        async with self._lock:
            mismatch: list[str] | None = None
            if type == "board.state" and isinstance(data.get("board"), list):
                chain = board_delta.chain_of(seat)
                enc = board_delta.encode(self._boards.get(chain), data)
                piles = (data.get("revealed"), data.get("looked_at"), data.get("combat"))
                if skip_same and enc.empty and not data.get("moves") and self._piles.get(chain) == piles:
                    return None
                data, mismatch = enc.data, enc.mismatch
                self._boards[chain] = enc.board
                self._piles[chain] = piles
            event = Event(seq=len(self._events), ts=time.time(), type=type, data=data, seat=seat)
            self._events.append(event)
            self._log(event)
            if mismatch is not None:
                # Never expected: the delta the writer made would not have
                # made the board, so the board went in whole (a reset).
                counters.inc("fullpod_board_delta_mismatches_total")
                log_event(
                    logger,
                    "board.delta_mismatch",
                    logging.WARNING,
                    game_id=self.game_id,
                    seq=event.seq,
                    seat=seat,
                    paths=mismatch,
                )
            if self.jsonl_path is not None:
                line = json.dumps(event.to_dict(), separators=(",", ":")) + "\n"
                await asyncio.to_thread(self._append_line, line)
            for queue in self._subscribers:
                queue.put_nowait(event)
        if self.on_event is not None:
            try:
                await self.on_event(event)
            except Exception:
                logger.exception("on_event failed (game %s, %s)", self.game_id, type)
        return event

    def board(self, seat: str | None) -> list | None:
        """`seat`'s current board, as its board.state events fold."""
        return self._boards.get(board_delta.chain_of(seat))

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

    async def subscribe_batches(self, since_seq: int = 0) -> AsyncIterator[list[Event]]:
        """`subscribe`, with the backlog from since_seq as one list first (the
        game socket encodes a long one off the loop, #130), then each live
        event as a list of one."""
        queue: asyncio.Queue[Event] = asyncio.Queue()
        async with self._lock:
            backlog = self._events[since_seq:]
            self._subscribers.append(queue)
        try:
            yield backlog
            while True:
                yield [await queue.get()]
        finally:
            self._subscribers.remove(queue)

    @staticmethod
    def load(jsonl_path: Path) -> EventStream:
        """Rebuild a stream from its JSONL file (replay/restart), folding each
        seat's boards so the next board.state diffs against the last one."""
        stream = EventStream(jsonl_path=jsonl_path)
        fold = board_delta.Fold()
        if jsonl_path.exists():
            with open(jsonl_path) as f:
                for line in f:
                    raw = json.loads(line)
                    event = Event(
                        seq=raw["seq"], ts=raw["ts"], type=raw["type"], data=raw["data"], seat=raw.get("seat")
                    )
                    stream._events.append(event)
                    if fold.event(raw) is not None:
                        chain = board_delta.chain_of(event.seat)
                        stream._piles[chain] = (
                            event.data.get("revealed"),
                            event.data.get("looked_at"),
                            event.data.get("combat"),
                        )
        stream._boards = fold.boards
        return stream
