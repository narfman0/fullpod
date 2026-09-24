"""The engine's own record into the event stream: `server_game_events.jsonl`
(written in the game dir by the engine's collector) is tailed as it grows
and each line becomes a stream event — turn changes, log lines, the AI
seats' decisions, the winner. On a resume, `replay_status.json` is followed
the same way. What the engine never writes (a game over the host reported
first) is emitted from the host's result.

The driver (`xmage_game.py`) owns the stream and the seats; these functions
take it as their first argument (the file split of 2026-09-17,
`docs/server-layout.md`)."""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fullpod_server.xmage_game import XMageGame


async def tail_engine_events(game: XMageGame) -> None:
    """Forward server_game_events.jsonl into the stream as it grows."""
    while True:
        await drain_engine_events(game)
        await asyncio.sleep(0.5)


async def drain_engine_events(game: XMageGame) -> None:
    """Forward every complete new line of the engine's event log."""
    path = game.game_dir / "server_game_events.jsonl"
    if not path.exists():
        return
    text = await asyncio.to_thread(path.read_text)
    for line in text[game.engine_offset :].splitlines(keepends=True):
        if not line.endswith("\n"):
            break
        game.engine_offset += len(line)
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            continue
        await forward_engine_event(game, raw)


async def forward_engine_event(game: XMageGame, raw: dict) -> None:
    etype = raw.get("type")
    # Replaying a record re-emits everything the stream already has (same
    # seqs, by construction); only what comes after the record is new.
    if game.resume_from is not None and etype != "game_end":
        seq = raw.get("seq")
        if isinstance(seq, int) and seq <= game.resume_hold_seq:
            return
    if etype == "turn_change":
        # Turn 1's change fires before the starting player is chosen (no
        # active player); hold the line until the first step that names one,
        # so every turn line in the log says whose turn it is (the client
        # counts rounds from them).
        if raw.get("active_player") is None:
            game.pending_turn = raw
            return
        await _turn_line(game, raw, raw.get("active_player"))
    elif etype == "phase_change" and game.pending_turn is not None and raw.get("active_player"):
        pending, game.pending_turn = game.pending_turn, None
        await _turn_line(game, pending, raw.get("active_player"))
    elif etype == "game_action":
        await game.stream.append("engine.message", {"text": raw.get("message", ""), "game_seq": raw.get("seq")})
    elif etype == "decision" and raw.get("player") in {a.user for a in game.ai_seats}:
        seat = next(a.seat for a in game.ai_seats if a.user == raw.get("player"))
        response = raw.get("response") or {}
        if response.get("type") == "open":
            return  # the question the game ended on, never answered
        label = response.get("name") or response.get("value") or response.get("type")
        await game.stream.append(
            "decision.taken",
            {"request_id": f"engine-{raw.get('seq')}", "choice": str(label), "label": str(label)},
            seat=seat,
        )
    elif etype == "game_end":
        if game.finished:
            return
        game.finished = True
        winner = raw.get("winner")
        await game.stream.append(
            "game.finished",
            {
                "result": f"Winner: {game.display.get(winner, winner)}",
                "winner": game.display.get(winner, winner),
                "life_totals": {game.display.get(k, k): v for k, v in (raw.get("life_totals") or {}).items()},
            },
        )


async def emit_finished_from_host(game: XMageGame, result: dict) -> None:
    """game.finished from the host's own game-over result (no engine game_end seen)."""
    winner = result.get("winner")
    data: dict = {"source": "host"}
    if result.get("player_dead") and not winner:
        text = "You lost"
    elif winner:
        # The engine username of the winning seat (pin/2026-09-24a; before it
        # the host sent XMage's sentence, "Player … is the winner").
        text = f"Winner: {game.display.get(winner, winner)}"
        data["winner"] = game.display.get(winner, winner)
    elif result.get("draw"):
        text = "Draw"
    else:
        text = "Game over"
    game.finished = True
    await game.stream.append("game.finished", {"result": text, **data})


async def watch_replay(game: XMageGame) -> None:
    """Follow the feeder's replay_status.json: progress into the log, and
    a divergence into game.resume_failed (the game stays paused, read-only)."""
    path = game.game_dir / "replay_status.json"
    last_said = -1
    while True:
        status: dict | None = None
        if path.exists():
            with contextlib.suppress(OSError, json.JSONDecodeError):
                status = json.loads(await asyncio.to_thread(path.read_text))
        if status:
            fed, total = int(status.get("fed") or 0), int(status.get("total") or game.resume_total)
            if status.get("divergence"):
                why = str(status["divergence"])
                game.replay_failure = why
                await game.stream.append("game.resume_failed", {"why": why, "fed": fed, "total": total})
                await game.stream.append(
                    "error",
                    {"message": f"Couldn't resume: the game didn't replay the same way ({why}). It stays replayable."},
                )
                game.replay_failed.set()
                return
            if status.get("done"):
                await game.stream.append("engine.message", {"text": f"Resumed — replayed {fed} decisions."})
                return
            step = max(1, total // 10)
            if last_said < 0 or fed // step != last_said // step:
                last_said = fed
                await game.stream.append("engine.message", {"text": f"Replaying decisions… {fed}/{total}"})
        await asyncio.sleep(0.5)


async def _turn_line(game: XMageGame, raw: dict, player: str) -> None:
    actor = game.display.get(player, player)
    await game.stream.append(
        "engine.message", {"text": f"— Turn {raw.get('turn')} ({actor}) —", "game_seq": raw.get("seq")}
    )
