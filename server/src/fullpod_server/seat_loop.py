"""The human seats' loop: ask the engine for this seat's next decision,
auto-pass the trivial windows, route the rest to the browser through the
DecisionRouter, send the answer back, and say what the engine said about it.
One coroutine per human seat; the game is over when any of them sees it.

The driver (`xmage_game.py`) owns the socket and the seats; these functions
take it as their first argument (the file split of 2026-09-17,
`docs/server-layout.md`)."""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING

from fullpod_server.bridge_protocol import (
    action_args_for,
    decision_meta,
    is_empty_priority_window,
    is_game_over,
    label_for_choice,
    options_for,
    should_auto_pass,
    summarize_decision,
    unassigned_blocks,
)
from fullpod_server.seats import HUMAN_SEAT, HumanSeat

if TYPE_CHECKING:
    from fullpod_server.xmage_game import XMageGame


async def human_loops(game: XMageGame) -> dict:
    """One loop per human seat; the game is over when any of them sees it.
    On a resume, a replay that diverges ends the session too (no
    game.finished: the game stays paused, read-only, with the reason)."""
    tasks = [asyncio.create_task(human_loop(game, h), name=f"seat-{h.seat}") for h in game.human_seats]
    if game.resume_from is not None:
        tasks.append(asyncio.create_task(game.replay_failed.wait(), name="replay-failed"))
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        first = next(iter(done))
        if first.get_name() == "replay-failed":
            return {"resume_failed": game.replay_failure}
        return first.result()
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(BaseException):
                await t


async def relay_chat(game: XMageGame, h: HumanSeat, result: dict) -> None:
    """The engine's messages to this seat — "[System] Couldn't pay for X…"
    when a cast is cancelled for lack of mana — arrive as `recent_chat` on
    the next result. Each is delivered once, to that seat."""
    for line in result.get("recent_chat") or []:
        text = str(line)
        if text.startswith("[System] "):
            await game.stream.append("engine.message", {"text": text.removeprefix("[System] ")}, seat=h.seat)


async def emit_board(game: XMageGame, h: HumanSeat, data: dict) -> None:
    """board.state for a seat: never older than the last one it was sent and
    never the same board twice. Same game_seq is not the same board — the
    engine's seq doesn't tick on every view change — so the gate is content."""
    seq = data.get("game_seq")
    if isinstance(seq, int):
        if seq < h.board_seq:
            return
        h.board_seq = seq
    sig = json.dumps(data.get("board"), sort_keys=True, separators=(",", ":"))
    if sig == h.board_sig and not data.get("moves"):
        return
    h.board_sig = sig
    await game.stream.append("board.state", data, seat=h.seat)


async def human_loop(game: XMageGame, h: HumanSeat) -> dict:
    """Drive one human seat until the game ends; returns the final result."""
    result = await game.next_decision(h)
    if h.seat == HUMAN_SEAT:
        elapsed = asyncio.get_running_loop().time() - game.started
        await game.stream.append(
            "engine.message", {"text": f"Table ready in {elapsed:.0f}s", "setup_seconds": round(elapsed, 1)}
        )
    while True:
        await relay_chat(game, h, result)
        if is_game_over(result):
            return result
        if not result.get("action_pending"):
            result = await game.next_decision(h)
            continue
        board = result.get("board")
        if board:
            await emit_board(game, h, {"board": board, "game_seq": result.get("game_seq")})
        if is_empty_priority_window(result) or should_auto_pass(result, h.user, game.stops_for(h.seat)):
            await game.answer(h, {"choice": "no"})
            result = await game.next_decision(h)
            continue
        choice = await game.router.ask(
            h.seat,
            summarize_decision(result),
            options_for(result),
            meta=decision_meta(result),
            labeler=lambda c: (
                "Undo (to the start of this turn)"
                if c == "__undo__:0"
                else "Undo (to the start of last turn)"
                if c.startswith("__undo__")
                else label_for_choice(c)
            ),
        )
        if choice.startswith("__undo__:"):
            turns = int(choice.split(":", 1)[1] or 0)
            rb = await game.client.call("rollback", {"game_id": game.game_dir.name, "seat": h.user, "turns": turns})  # type: ignore[attr-defined]
            if not rb.get("success"):
                await game.stream.append(
                    "engine.message",
                    {"text": f"Undo not possible: {rb.get('error') or 'the engine declined'}"},
                    seat=h.seat,
                )
            result = await game.next_decision(h)
            continue
        answered = await game.answer(h, action_args_for(choice))
        if not answered.get("success"):
            note = f"Engine rejected that: {answered.get('error')}"
            if answered.get("retryable", True):
                # The question is still pending; next_decision returns it again.
                await game.stream.append("engine.message", {"text": note}, seat=h.seat)
            else:
                await game.stream.append("error", {"message": note}, seat=h.seat)
            result = await game.next_decision(h)
            continue
        result = await game.next_decision(h)
        if choice.startswith("blk:"):
            lost = unassigned_blocks(choice, result)
            if lost:
                names = {
                    c.get("id"): c.get("name")
                    for p in (result.get("board") or [])
                    for c in (p.get("battlefield") or [])
                }
                for b_id, a_id in lost:
                    await game.stream.append(
                        "engine.message",
                        {
                            "text": f"{names.get(b_id, b_id)} can't block {names.get(a_id, a_id)} — the engine left it unassigned"
                        },
                        seat=h.seat,
                    )
