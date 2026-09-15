"""Decision routing between game drivers and the human's websocket.

A game driver awaits `ask()`; the websocket layer resolves it with `answer()`
when the browser replies. Decisions are also events on the stream, so the log,
reconnect catch-up, and replays all see them.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from fullpod_server.events import EventStream


@dataclass(frozen=True)
class DecisionOption:
    id: str
    label: str
    detail: str = ""
    # What on the board this option refers to, so the client can make the
    # card itself the control: {"card": "p3", "kind": "cast"} or
    # {"player": "AI-1", "kind": "target"}. None for abstract choices.
    ref: dict | None = None

    def to_dict(self) -> dict:
        out: dict = {"id": self.id, "label": self.label}
        if self.detail:
            out["detail"] = self.detail
        if self.ref:
            out["ref"] = self.ref
        return out


@dataclass
class DecisionRouter:
    stream: EventStream
    _pending: dict[str, asyncio.Future[str]] = field(default_factory=dict)

    async def ask(
        self,
        seat: str,
        message: str,
        options: list[DecisionOption],
        timeout: float | None = None,
        meta: dict | None = None,
        labeler: Callable[[str], str | None] | None = None,
    ) -> str:
        """Emit decision.requested, wait for the seat's answer, emit decision.taken.

        `meta` is merged into the request event (kind, multi-select, combat
        info) so the client can pick an interaction instead of a button list.
        `labeler` names composite answers (e.g. "atk:p1,p2") for the log.
        Returns the chosen option id. Raises TimeoutError if timeout elapses.
        """
        assert options, "a decision needs at least one option"
        request_id = uuid.uuid4().hex
        future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        await self.stream.append(
            "decision.requested",
            {
                **(meta or {}),
                "request_id": request_id,
                "message": message,
                "options": [o.to_dict() for o in options],
            },
            seat=seat,
        )
        try:
            choice = await (asyncio.wait_for(future, timeout) if timeout else future)
        finally:
            self._pending.pop(request_id, None)
        label = next((o.label for o in options if o.id == choice), None)
        if label is None and labeler is not None:
            label = labeler(choice)
        if label is None:
            label = choice
        await self.stream.append(
            "decision.taken",
            {"request_id": request_id, "choice": choice, "label": label},
            seat=seat,
        )
        return choice

    def answer(self, request_id: str, choice: str) -> bool:
        """Resolve a pending decision. Returns False for unknown/already-answered."""
        future = self._pending.get(request_id)
        if future is None or future.done():
            return False
        future.set_result(choice)
        return True
