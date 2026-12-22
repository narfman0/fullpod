"""The game websocket (docs/api.md): the seat's own view of the stream,
decisions, undo and stops. The visibility rules it applies are `games.py`'s
(`may_see`, `my_seat`); this is the one route that speaks the socket."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Iterator

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from fullpod_server import board_delta
from fullpod_server.bridge_protocol import PASS_UNTIL_KINDS, REPEAT_MAX
from fullpod_server.deps import identity_or_none, ws_services
from fullpod_server.read_gate import LIVE_TAIL_EVENTS, Reader, Ticket, admit, encode_slot
from fullpod_server.routes.games import may_see, my_seat, redact, stream_finished
from fullpod_server.seat_loop import REPEAT, TAKE_BACK

router = APIRouter()

# Player chat (docs/game-runtime.md "Player chat"): what one message may be,
# and how often a seat may send one. Table manners, not configuration — the
# numbers are here rather than in the environment.
CHAT_MAX_CHARS = 500
CHAT_BURST = 5
CHAT_WINDOW_S = 10.0

# The largest message a client sends (#122), measured from `web/src/api.ts`:
# a decision whose composed answer lists every attacker or blocker on the
# board (`atk:p12>P2,…`, `blk:p7:p2,…`, `amts:3,1,…`) — under 2 KB at 200
# creatures, since the ids are the bridge's short `p<n>` — or a chat line of
# `CHAT_MAX_CHARS` four-byte characters, 2 KB. A frame over `WS_MAX_BYTES` is
# refused with 1009. The same number is uvicorn's `--ws-max-size` (the
# Dockerfile's CMD and `make server`), which refuses it before it is
# buffered; `--ws-max-queue` holds a socket to `WS_MAX_QUEUE` unread frames.
WS_MAX_BYTES = 64 * 1024
WS_MAX_QUEUE = 4
MAX_SOCKETS_PER_ACCOUNT = 12
# Game-socket joins a minute, per account (#132): a reconnect's tail is free
# of the read gate, so a client rejoining as fast as it can still made the
# box subscribe, redact and send a 200-event tail each time. A player's
# reconnects (a tab or three after a deploy, a phone on a bad network with
# its backoff) are a handful a minute. The owner is not limited.
SOCKET_JOINS_PER_MINUTE = 30

# A long backlog (#130) is redacted and encoded in a thread this many events
# at a time, one chunk per turn of the encode slot, and sent yielding to the
# loop every `SEND_BATCH` frames: other readers' chunks and the games being
# played go between.
BACKLOG_CHUNK = 500
SEND_BATCH = 50


def open_sockets(ws: WebSocket, pool: str = "game_sockets") -> dict[str, int]:
    """Open sockets by account id, for this app (`MAX_SOCKETS_PER_ACCOUNT`):
    `game_sockets` (`/ws/games`) or `table_sockets` (`/ws/tables`)."""
    state = ws.app.state
    if not hasattr(state, pool):
        setattr(state, pool, {})
    return getattr(state, pool)


@contextlib.contextmanager
def socket_slot(ws: WebSocket, pool: str, user_id: str) -> Iterator[bool]:
    """One of the account's `MAX_SOCKETS_PER_ACCOUNT` slots in `pool` for as
    long as the block runs: yields False (nothing held) when they are all
    taken, and the caller closes the socket with 4429."""
    sockets = open_sockets(ws, pool)
    if sockets.get(user_id, 0) >= MAX_SOCKETS_PER_ACCOUNT:
        yield False
        return
    sockets[user_id] = sockets.get(user_id, 0) + 1
    try:
        yield True
    finally:
        left = sockets.get(user_id, 1) - 1
        if left > 0:
            sockets[user_id] = left
        else:
            sockets.pop(user_id, None)


def seat_label(game, seat: str) -> str:
    """The name this seat plays under, as `game.created` recorded it."""
    for e in game.stream.snapshot():
        if e.type == "game.created":
            return e.data.get("seat_labels", {}).get(seat) or seat
    return seat


async def _refuse(ws: WebSocket, reason: str) -> None:
    """Close with 4429. A client that rejoins in a loop has often left
    already; the close to a gone socket is not an error of ours."""
    with contextlib.suppress(WebSocketDisconnect, RuntimeError, OSError):
        await ws.close(code=4429, reason=reason)


@router.websocket("/ws/games/{game_id}")
async def game_socket(ws: WebSocket, game_id: str, since: int = 0, sync: int = 1) -> None:
    svc = ws_services(ws)
    # Accept before refusing: a close() before accept() is sent as an HTTP
    # 403 handshake rejection, which reaches the browser as a bare 1006 —
    # indistinguishable from a dropped network, so the client retried a
    # game the server no longer had, forever ("reconnecting…" after a
    # phone slept through a machine restart). After accept, the 4xxx
    # close codes below actually arrive.
    await ws.accept()
    game = svc.registry.get(game_id)
    if game is None:
        await ws.close(code=4004, reason="unknown game")
        return
    ident = identity_or_none(svc, ws.cookies, ws.headers)
    if ident is None:
        await ws.close(code=4401, reason="sign in required")
        return
    if not may_see(game, ident):
        await ws.close(code=4403, reason="not your game")
        return
    # One account's sockets, across every game (#122): each holds a pump, a
    # subscription and up to `WS_MAX_QUEUE` frames of `WS_MAX_BYTES`, and any
    # public game takes a watcher, so the count is capped. The cap sits far
    # over a player's real use (a game in two tabs, a third watching another).
    with socket_slot(ws, "game_sockets", ident.user_id) as held:
        if not held:
            await _refuse(ws, "too many open game sockets")
            return
        if not ident.is_owner and await asyncio.to_thread(
            svc.links.limited, f"ws-joins:{ident.user_id}", SOCKET_JOINS_PER_MINUTE, 60
        ):
            await _refuse(ws, "reconnecting too often — wait a moment")
            return
        await _serve(ws, svc, game, game_id, ident, since, bool(sync))


async def _join(ws: WebSocket, svc, game, game_id: str, ident, seat: str | None, since: int, sync: bool):
    """A join that costs a whole record goes through the read gate like any
    other read (#130): a backlog longer than a live tail (a page load is
    `since=0`), or a `board.sync` that would fold more than one. Admitted, it
    is charged to the account (seated or not) and is the account's one
    costly read until the backlog is sent; refused, the socket closes 4429
    and the client waits out its backoff. A reconnect's tail is free.
    Returns (the ticket — None for a free join, False when refused — and
    the fold plan `_play` follows: whether the fold is long, and the cached
    fold it may extend instead). The plan is decided here, once, with the
    cached fold held: if the cache dropped it while the join awaited, `_play`
    would otherwise fold the whole stream for a join that was never charged."""
    long_backlog = game.stream.last_seq + 1 - since > LIVE_TAIL_EVENTS
    wants_fold = sync and since > 0
    cached = board_delta.cached_stream_index(game_id, game.stream) if wants_fold else None
    long_fold = wants_fold and board_delta.unfolded(game_id, game.stream) > LIVE_TAIL_EVENTS
    plan = (long_fold, cached)
    if not (long_backlog or long_fold):
        return None, plan
    try:
        return await admit(svc, Reader.account(ident), seated=seat is not None), plan
    except HTTPException as exc:
        await _refuse(ws, str(exc.detail)[:120])
        return False, plan


async def _serve(ws: WebSocket, svc, game, game_id: str, ident, since: int, sync: bool) -> None:
    seat = my_seat(game, ident)
    human_seats: list[str] = list(game.human_seats)
    since = max(0, min(since, game.stream.last_seq + 1))
    ticket, fold_plan = await _join(ws, svc, game, game_id, ident, seat, since, sync)
    if ticket is False:
        return
    try:
        await _play(ws, svc, game, game_id, ident, seat, human_seats, since, sync, ticket, fold_plan)
    finally:
        if ticket is not None:
            ticket.release()


async def _play(
    ws: WebSocket,
    svc,
    game,
    game_id: str,
    ident,
    seat: str | None,
    human_seats: list[str],
    since: int,
    sync: bool,
    ticket: Ticket | None,
    fold_plan: tuple[bool, board_delta.BoardIndex | None] = (False, None),
) -> None:
    # Tell the client which seat it is (None = spectator); the client keys
    # its hand/decisions off this instead of assuming "You". `idle_seat_s`
    # is when an unanswered seat is "taking a while" and the host may Skip.
    # `last_seq` is where the record stood as you connected — everything up to
    # it was already said when you arrived (the chat's unread count leans on it).
    await ws.send_text(
        json.dumps(
            {
                "type": "seat",
                "seat": seat,
                "human_seats": human_seats,
                "idle_seat_s": svc.idle_seat_s,
                "last_seq": game.stream.last_seq,
            }
        )
    )
    if seat is not None:
        game.seat_connected(seat)

    def visible_dict(event: dict) -> dict | None:
        """Per-seat privacy (`games.redact`): the same rule the REST reads apply."""
        return redact(event, seat, human_seats)

    def visible(event) -> dict | None:
        return visible_dict(event.to_dict())

    def frames(events: list) -> list[str]:
        return [json.dumps({"type": "event", "event": out}) for e in events if (out := visible(e)) is not None]

    async def send_backlog(events: list) -> bool:
        """A long backlog off the loop (#130): False when the watcher was
        shown out on the way."""
        for i in range(0, len(events), BACKLOG_CHUNK):
            if seat is None and not may_see(game, ident):
                await ws.close(code=4403, reason="this game is now private")
                return False
            async with encode_slot():
                chunk = await asyncio.to_thread(frames, events[i : i + BACKLOG_CHUNK])
            for k, frame in enumerate(chunk, 1):
                await ws.send_text(frame)
                if k % SEND_BATCH == 0:
                    await asyncio.sleep(0)
        return True

    async def pump_events() -> None:
        first = True
        async for batch in game.stream.subscribe_batches(since_seq=since):
            if first:
                first = False
                if len(batch) > LIVE_TAIL_EVENTS:
                    if not await send_backlog(batch):
                        return
                    batch = []
                if ticket is not None:
                    ticket.release()  # the costly part is sent
            for event in batch:
                # A watcher of a game the host just made private is shown out.
                if seat is None and event.type == "game.visibility" and not may_see(game, ident):
                    await ws.close(code=4403, reason="this game is now private")
                    return
                out = visible(event)
                if out is not None:
                    await ws.send_text(json.dumps({"type": "event", "event": out}))

    # Boards are deltas against the seat's previous board (#76): a socket
    # that starts mid-stream gets each seat's board from before `since`
    # whole, folded in memory and redacted like the events after it, so the
    # deltas that follow have a base. Sent, never written to the stream.
    # `sync=0` is a client that has the stream so far (the board's own
    # reconnect), which has its bases and takes none. A fold longer than a
    # live tail runs in a thread (#130; `_join` admitted it).
    if sync and since > 0:
        long_fold, base = fold_plan
        if long_fold:
            async with encode_slot():
                base = await asyncio.to_thread(board_delta.refold_stream, game_id, game.stream, game.stream.snapshot())
        # Not long when `_join` asked: the fold it held (`base`) stands in for
        # the cache's if that was dropped since, so only the tail is folded.
        index = board_delta.index_for_stream(game_id, game.stream, base)
        for seq, board_seat, board in index.latest_before(since):
            out = visible_dict({"seq": seq, "type": "board.state", "seat": board_seat, "data": {"board": board}})
            if out is not None:
                await ws.send_text(
                    json.dumps({"type": "board.sync", "seq": seq, "seat": board_seat, "board": out["data"]["board"]})
                )

    pump = asyncio.create_task(pump_events())
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw.encode()) > WS_MAX_BYTES:
                # Nothing the client sends comes near it (the module notes);
                # 1009 is the protocol's "message too big".
                await ws.close(code=1009, reason="message too big")
                return
            msg = json.loads(raw)
            kind = msg.get("type")
            if kind == "decision":
                # Only an answer the question takes (`DecisionRouter.offers`):
                # an offered option id or one the client composes from them.
                # Anything else is refused here and the question stays
                # pending; the markers (undo, pass until, repeat) have their
                # own messages below.
                request_id, choice = str(msg.get("request_id")), str(msg.get("choice"))
                if seat is not None and request_id in game.router.pending_for(seat):
                    ok = game.router.offers(request_id, choice) and game.router.answer(request_id, choice, seat=seat)
                    why = "that answer isn't one this question takes"
                else:
                    ok, why = False, "decision already answered, unknown, or not yours"
                if not ok:
                    await ws.send_text(json.dumps({"type": "error", "kind": kind, "message": why}))
            elif kind == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
            elif kind == "undo":
                # Undo = answer our pending decision with the rollback marker;
                # the driver turns it into the engine's rollback request.
                turns = max(0, min(3, int(msg.get("turns") or 0)))
                pending = game.router.pending_for(seat) if seat else []
                ok = bool(pending) and game.router.answer(pending[0], f"__undo__:{turns}", seat=seat)
                if not ok:
                    await ws.send_text(
                        json.dumps(
                            {
                                "type": "error",
                                "kind": kind,
                                "message": "Undo needs a pending decision (wait for your priority)",
                            }
                        )
                    )
            elif kind == "take_back":
                # Untap the mana tapped at this window (docs/game-runtime.md
                # "Undo"): the marker the driver turns into the engine's take_back.
                pending = game.router.pending_for(seat) if seat else []
                ok = bool(pending) and game.router.answer(pending[0], TAKE_BACK, seat=seat)
                if not ok:
                    await ws.send_text(
                        json.dumps(
                            {"type": "error", "kind": kind, "message": "Take back needs a pending priority window"}
                        )
                    )
            elif kind == "pass_until":
                # Pass until a chosen window (docs/board-ui.md "Hold Pass"): like
                # undo, it answers our pending decision with a marker the driver
                # turns into the pass and the hold that follows it.
                if msg.get("until") is None:
                    # "Stop holding": drop the hold, answering nothing — the
                    # question the seat is on (blocks, mid-hold) is still theirs.
                    ok = seat is not None and await game.stop_pass_until(seat)
                    if not ok:
                        await ws.send_text(
                            json.dumps({"type": "error", "kind": kind, "message": "Nothing to stop: no hold is armed"})
                        )
                    continue
                until = str(msg.get("until") or "")
                pending = game.router.pending_for(seat) if seat else []
                ok = (
                    until in PASS_UNTIL_KINDS
                    and bool(pending)
                    and game.router.answer(pending[0], f"__pass_until__:{until}", seat=seat)
                )
                if not ok:
                    await ws.send_text(
                        json.dumps(
                            {"type": "error", "kind": kind, "message": "Pass until… needs a pending priority window"}
                        )
                    )
            elif kind == "repeat":
                # The loop banner's "Repeat ×N" (docs/game-runtime.md "Decisions
                # in play"): the same marker mechanism — it answers our pending
                # decision, and the driver arms the repeat and gives the loop's
                # answers from that question on. `times` of 0 (or none) stops
                # one that is running, answering nothing.
                try:
                    times = int(msg.get("times") or 0)
                except (TypeError, ValueError):
                    times = 0
                if times <= 0:
                    ok = seat is not None and await game.stop_repeat(seat)
                    if not ok:
                        await ws.send_text(
                            json.dumps(
                                {"type": "error", "kind": kind, "message": "Nothing to stop: no repeat is running"}
                            )
                        )
                    continue
                pending = game.router.pending_for(seat) if seat else []
                ok = bool(pending) and game.router.answer(pending[0], f"{REPEAT}{min(times, REPEAT_MAX)}", seat=seat)
                if not ok:
                    await ws.send_text(
                        json.dumps(
                            {
                                "type": "error",
                                "kind": kind,
                                "message": "Repeat needs a pending decision (wait for the loop's next question)",
                            }
                        )
                    )
            elif kind == "forget_answers":
                # Forget the answers this seat told the engine to keep giving
                # (docs/board-ui.md "Remembered answers"). Not an answer to
                # anything: it can be sent between questions.
                ok = seat is not None and await game.forget_answers(seat)
                if not ok:
                    await ws.send_text(
                        json.dumps({"type": "error", "kind": kind, "message": "Nothing to forget at this table"})
                    )
            elif kind == "chat":
                # A line of table talk (docs/game-runtime.md "Player chat"):
                # an event like any other, so the log, `?since=` and the
                # replay carry it. Spectators read it; they never write it.
                text = str(msg.get("text") or "").strip()
                if seat is None:
                    why = "Spectators can read the chat, not write to it"
                elif not game.rules.get("chat", True):
                    why = "Chat is off at this table"
                elif stream_finished(game):
                    why = "This game is over — its chat is a record now"
                elif not text or len(text) > CHAT_MAX_CHARS:
                    why = f"A chat message is 1 to {CHAT_MAX_CHARS} characters"
                elif not game.chat_allowed(seat, CHAT_BURST, CHAT_WINDOW_S):
                    why = "Slow down a moment — too many messages"
                else:
                    why = None
                    await game.stream.append("chat.message", {"text": text, "name": seat_label(game, seat)}, seat=seat)
                if why is not None:
                    await ws.send_text(json.dumps({"type": "error", "kind": kind, "message": why}))
            elif kind == "stops":
                applied = seat is not None and game.set_full_control(bool(msg.get("full_control")), seat=seat)
                await ws.send_text(
                    json.dumps({"type": "stops", "full_control": bool(msg.get("full_control")), "applied": applied})
                )
            else:
                await ws.send_text(
                    json.dumps({"type": "error", "kind": kind, "message": f"unknown message type: {kind}"})
                )
    except WebSocketDisconnect:
        pass
    finally:
        pump.cancel()
        with contextlib.suppress(BaseException):
            await pump
        if seat is not None:
            game.seat_disconnected(seat, svc.disconnect_grace_s, seat_label(game, seat))
