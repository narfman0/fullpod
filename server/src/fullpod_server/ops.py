"""Background housekeeping (docs/app-health.md), one loop the lifespan runs
beside the app: the engine watchdog, the keepalive that holds the box up
while a game runs, the stuck-game detector, the daily digest, the
idle-table sweep and the report sweep. Every step is guarded so
one failure can't stop the others. Its knobs are read here
(`FULLPOD_DIGEST_HOUR`, `FULLPOD_OPS_INTERVAL_S`; docs/configuration.md)."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import UTC, datetime

from fullpod_server import reports as rp
from fullpod_server.auth import owner_email
from fullpod_server.health import alerts, digest_text, metrics, stuck_seconds
from fullpod_server.oplog import log_event
from fullpod_server.services import Services
from fullpod_server.usage import ledger

logger = logging.getLogger("fullpod_server.app")

DIGEST_HOUR = os.environ.get("FULLPOD_DIGEST_HOUR", "8")
OPS_INTERVAL_S = float(os.environ.get("FULLPOD_OPS_INTERVAL_S", "5"))


async def ops_loop(svc: Services, server) -> None:
    """Background housekeeping (docs/app-health.md): the engine watchdog,
    the stuck-game detector, the daily digest, the report sweep. Every step
    is guarded so one failure can't stop the others."""
    restart_failures = 0
    swept_day = ""
    while True:
        try:
            if server is not None and server.exited and not server.starting:
                log_event(logger, "engine.exited", logging.ERROR, returncode=server.info()["returncode"])
                n = await svc.registry.abort_all("The game engine crashed — it is being restarted; start a new game")
                if n:
                    log_event(logger, "engine.games_aborted", logging.WARNING, games=n)
                try:
                    await server.start()
                    restart_failures = 0
                    log_event(logger, "engine.restarted", restarts=server.restarts)
                except Exception:
                    restart_failures += 1
                    logger.exception("engine restart failed (%d)", restart_failures)
                    await asyncio.sleep(min(300, 10 * 2**restart_failures))
                    continue
            await _ping_engine(svc, server)
            # Hold the box up while a game runs (keepalive.py): the proxy's
            # autostop counts this connection, not a phone that went dark.
            await svc.keepalive.tick(len(svc.registry.running()))
            await _flag_stuck_games(svc)
            await _maybe_send_digest(svc)
            n_tables = await asyncio.to_thread(svc.tables.sweep_idle)
            if n_tables:
                log_event(logger, "tables.swept", closed=n_tables)
            today = datetime.now(UTC).date().isoformat()
            if swept_day != today:
                swept_day = today
                n = await asyncio.to_thread(rp.sweep_reports, svc.data_dir, svc.report_keep_days)
                if n:
                    log_event(logger, "reports.swept", removed=n, keep_days=svc.report_keep_days)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("ops loop step failed")
        await asyncio.sleep(OPS_INTERVAL_S)


async def _ping_engine(svc: Services, server) -> None:
    """Ask the engine how many games it still holds, so `/api/status` and the
    health page can put that next to what the app knows (docs/app-health.md
    "Orphans"). One short call on a connection kept for it; failure is the
    engine's own state, already alerted on.

    The app's own count is read here, the moment the answer lands, because the
    two numbers only mean anything as a pair: taken apart they differ by every
    game that is mid-shutdown (`SeatEngine.note_orphans`)."""
    ping = getattr(server, "ping", None)
    if ping is None:
        return
    await ping()
    note = getattr(server, "note_orphans", None)
    if note is not None:
        note(len(svc.registry.games))


async def _flag_stuck_games(svc: Services) -> None:
    """A quiet running game that isn't waiting on a person gets one `error`
    event (so the log and the health page show it) — the game itself is
    left alone; the person can still leave it."""
    now = time.time()
    for game in svc.registry.running():
        last = game.stream.last_ts
        if game.stuck_flagged or last is None or now - last < stuck_seconds():
            continue
        waiting = set(game.router._seats.values())
        if waiting & set(game.human_seats):
            continue
        game.stuck_flagged = True
        log_event(logger, "game.stuck", logging.ERROR, game_id=game.game_id, quiet_s=round(now - last))
        await game.stream.append(
            "error",
            {
                "message": f"Nothing has happened for {int((now - last) // 60)} min — the engine or a pilot may be stuck",
                "stuck": True,
            },
        )


async def _maybe_send_digest(svc: Services) -> None:
    if not DIGEST_HOUR.strip():
        return
    now = datetime.now(UTC)
    if now.hour < int(DIGEST_HOUR):
        return
    today = now.date().isoformat()
    doc = svc.flags.store.get("ops", "digest") or {}
    if doc.get("last") == today:
        return
    svc.flags.store.put("ops", "digest", {"last": today, "ts": time.time()})
    m = await asyncio.to_thread(metrics, svc.data_dir, ledger().rows(), live_ids=set(svc.registry.games), days=2)
    usage = await asyncio.to_thread(ledger().summary)
    health = await asyncio.to_thread(svc.health)
    text = digest_text(m, usage, alerts(health, usage))
    await asyncio.to_thread(svc.links.sender.notify, owner_email(), f"Full Pod digest {today}", text)
    log_event(logger, "digest.sent", date=today, sender=svc.links.sender.kind)
