"""The game websocket (docs/api.md): the seat's own view of the stream,
decisions, undo and stops. The visibility rules it applies are `games.py`'s
(`may_see`, `my_seat`); this is the one route that speaks the socket."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Iterator

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from fullpod_server import board_delta
from fullpod_server.bridge_protocol import PASS_UNTIL_KINDS, REPEAT_MAX
from fullpod_server.deps import identity_or_none, ws_services
from fullpod_server.routes.games import may_see, my_seat, redact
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


@router.websocket("/ws/games/{game_id}")
async def game_socket(ws: WebSocket, game_id: str, since: int = 0) -> None:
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
            await ws.close(code=4429, reason="too many open game sockets")
            return
        await _serve(ws, svc, game, game_id, ident, since)


async def _serve(ws: WebSocket, svc, game, game_id: str, ident, since: int) -> None:
    seat = my_seat(game, ident)
    human_seats: list[str] = list(game.human_seats)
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

    async def pump_events() -> None:
        async for event in game.stream.subscribe(since_seq=since):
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
    if since > 0:
        index = board_delta.index_for_stream(game_id, game.stream)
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
                elif any(e.type == "game.finished" for e in game.stream.snapshot()):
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
