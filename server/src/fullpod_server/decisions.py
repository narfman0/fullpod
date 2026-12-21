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
    # A mana source: what tapping it actually adds ("{G}{G}" for a Forest
    # under Mana Reflection), as the engine works it out with the board's
    # replacements applied. The client counts a payment from this; the rules
    # text in `detail` can't see a doubler (docs/board-ui.md).
    produces: str = ""
    # What on the board this option refers to, so the client can make the
    # card itself the control: {"card": "p3", "kind": "cast"} or
    # {"player": "AI-1", "kind": "target"}. None for abstract choices.
    ref: dict | None = None
    # A mana prompt's floating mana of one colour: {"count": 3}. The board
    # renders it as a chip that joins the selection (once per pip spent), not
    # a button that answers (docs/board-ui.md "Paying with several sources").
    pool: dict | None = None

    def to_dict(self) -> dict:
        out: dict = {"id": self.id, "label": self.label}
        if self.detail:
            out["detail"] = self.detail
        if self.produces:
            out["produces"] = self.produces
        if self.ref:
            out["ref"] = self.ref
        if self.pool:
            out["pool"] = self.pool
        return out


@dataclass
class DecisionRouter:
    stream: EventStream
    _pending: dict[str, asyncio.Future[str]] = field(default_factory=dict)
    _seats: dict[str, str] = field(default_factory=dict)
    _options: dict[str, list[DecisionOption]] = field(default_factory=dict)
    _accepts: dict[str, Callable[[str], bool]] = field(default_factory=dict)
    # When each pending request was asked (the loop's clock): a host's Skip
    # answers only the ones a seat has sat on past the idle threshold.
    _asked: dict[str, float] = field(default_factory=dict)
    # A request's own do-nothing answer, when the first-option rule would be
    # wrong (undo consent: an absent or skipped seat never says Allow).
    _defaults: dict[str, str] = field(default_factory=dict)

    async def ask(
        self,
        seat: str,
        message: str,
        options: list[DecisionOption],
        timeout: float | None = None,
        meta: dict | None = None,
        labeler: Callable[[str], str | None] | None = None,
        accepts: Callable[[str], bool] | None = None,
        default: str | None = None,
    ) -> str:
        """Emit decision.requested, wait for the seat's answer, emit decision.taken.

        `meta` is merged into the request event (kind, multi-select, combat
        info) so the client can pick an interaction instead of a button list.
        `labeler` names composite answers (e.g. "atk:p1,p2") for the log.
        `accepts` says which answers besides the offered option ids a browser
        may send (the composed ones, `atk:p1,p2`); `offers` asks it.
        `default` is the answer `safe_default` gives — a skip or the
        disconnect grace — instead of the guessed one.
        Returns the chosen option id. Raises TimeoutError if timeout elapses.
        """
        assert options, "a decision needs at least one option"
        request_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        future: asyncio.Future[str] = loop.create_future()
        self._pending[request_id] = future
        self._asked[request_id] = loop.time()
        self._seats[request_id] = seat
        self._options[request_id] = list(options)
        if accepts is not None:
            self._accepts[request_id] = accepts
        if default is not None:
            assert any(o.id == default for o in options), "a default must be one of the options"
            self._defaults[request_id] = default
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
            self._seats.pop(request_id, None)
            self._options.pop(request_id, None)
            self._accepts.pop(request_id, None)
            self._asked.pop(request_id, None)
            self._defaults.pop(request_id, None)
        label = next((o.label for o in options if o.id == choice), None)
        if label is None and labeler is not None:
            # A label is for the log; one that can't be worked out never
            # costs the answer (the choice itself stands in).
            try:
                label = labeler(choice)
            except Exception:
                label = None
        if label is None:
            label = choice
        await self.stream.append(
            "decision.taken",
            {"request_id": request_id, "choice": choice, "label": label},
            seat=seat,
        )
        return choice

    def answer(self, request_id: str, choice: str, seat: str | None = None) -> bool:
        """Resolve a pending decision. Returns False for unknown/already-answered,
        or when `seat` is given and the request belongs to another seat."""
        future = self._pending.get(request_id)
        if future is None or future.done():
            return False
        if seat is not None and self._seats.get(request_id) != seat:
            return False
        future.set_result(choice)
        return True

    def offers(self, request_id: str, choice: str) -> bool:
        """Whether `choice` is an answer the pending request takes from a
        browser: one of its option ids, or a composed answer its `accepts`
        allows. Anything else — a malformed `amt:x`, a marker the server
        sends itself (`__undo__:1` has its own socket message) — is refused
        before it reaches the seat's loop, and the request stays pending
        (docs/game-runtime.md "Decisions in play"). False for an unknown
        request too."""
        options = self._options.get(request_id)
        if options is None:
            return False
        if any(o.id == choice for o in options):
            return True
        accepts = self._accepts.get(request_id)
        if accepts is None:
            return False
        try:
            return bool(accepts(choice))
        except Exception:
            return False

    def pending_for(self, seat: str, idle_for: float | None = None) -> list[str]:
        """A seat's unanswered requests; with `idle_for`, only the ones asked
        at least that many seconds ago."""
        now = asyncio.get_running_loop().time() if idle_for is not None else 0.0
        return [
            rid
            for rid, s in self._seats.items()
            if s == seat
            and not self._pending[rid].done()
            and (idle_for is None or now - self._asked.get(rid, now) >= idle_for)
        ]

    def safe_default(self, request_id: str) -> str | None:
        """The do-nothing answer for a pending decision: the request's own
        `default` when it was asked with one (undo consent's is Deny), else
        decline/pass/no blocks, else the first option. Used for a seat whose
        player has dropped, and for one the host skips."""
        options = self._options.get(request_id)
        if not options:
            return None
        if request_id in self._defaults:
            return self._defaults[request_id]
        for o in options:
            if o.id == "no":
                return o.id
        for o in options:
            if "pass" in o.label.lower() or "decline" in o.label.lower() or "no " in o.label.lower():
                return o.id
        return options[0].id
