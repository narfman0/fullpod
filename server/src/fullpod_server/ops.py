"""Background housekeeping (docs/app-health.md), one loop the lifespan runs
beside the app: the engine watchdog, the keepalive that holds the box up
while a game runs, the stuck-game detector, the daily digest, the
idle-table sweep, the report sweep, the rate-counter sweep, and the bucket's three (docs/production.md
step 5): the uploads a game's own stop didn't finish, the cache's prune and
the nightly store dump. Every step is guarded so one failure can't stop the
others. Its knobs are read here (`FULLPOD_DIGEST_HOUR`,
`FULLPOD_OPS_INTERVAL_S`, `FULLPOD_BACKUP_INTERVAL_S`; docs/configuration.md)."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import UTC, datetime

from fullpod_server import store_dump
from fullpod_server.auth import owner_email
from fullpod_server.health import alerts, digest_news, digest_text, metrics, stuck_seconds
from fullpod_server.oplog import log_event
from fullpod_server.services import Services
from fullpod_server.usage import ledger

logger = logging.getLogger("fullpod_server.app")

DIGEST_HOUR = os.environ.get("FULLPOD_DIGEST_HOUR", "8")
OPS_INTERVAL_S = float(os.environ.get("FULLPOD_OPS_INTERVAL_S", "5"))
# The bucket (archive.py): how often the loop looks for games whose copy is
# behind, how many uploads run at once, and how often the cache is pruned.
BACKUP_INTERVAL_S = float(os.environ.get("FULLPOD_BACKUP_INTERVAL_S", "60"))
BACKUP_AT_ONCE = 2
PRUNE_INTERVAL_S = 3600.0
# The Postgres read each of these costs is bytes off Neon's free allowance
# (it bills what leaves the database), so neither runs every tick: the
# retry reads the whole games index only when a row changed since its last
# look (or this long has passed, a net for a write made outside this
# process), and idle tables are looked for once a minute.
BACKUP_RECHECK_S = 600.0
TABLE_SWEEP_INTERVAL_S = 60.0
# The sign-in rate counters past every window: one DELETE, no read, an hour
# apart (auth.RateLimiter.sweep; issue #121 took it out of the request).
RATE_SWEEP_INTERVAL_S = 3600.0


async def ops_loop(svc: Services, server) -> None:
    """Background housekeeping (docs/app-health.md): the engine watchdog,
    the stuck-game detector, the daily digest, the report sweep, the
    bucket's retries, the cache's prune and the nightly store dump. Every
    step is guarded so one failure can't stop the others."""
    restart_failures = 0
    uploads: set[asyncio.Task] = set()
    swept_day = ""
    last_backup = 0.0
    last_table_sweep = 0.0
    last_rate_sweep = 0.0
    # The first prune an hour after boot: a boot is busy enough.
    last_prune = time.monotonic()
    while True:
        try:
            if server is not None and server.exited and not server.starting:
                log_event(logger, "engine.exited", logging.ERROR, returncode=server.info()["returncode"])
                _upload_crash_log(server, uploads)
                n = await svc.registry.engine_crashed()
                if n:
                    log_event(logger, "engine.games_parked", logging.WARNING, games=n)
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
            if time.monotonic() - last_table_sweep >= TABLE_SWEEP_INTERVAL_S:
                last_table_sweep = time.monotonic()
                n_tables = await asyncio.to_thread(svc.tables.sweep_idle)
                if n_tables:
                    log_event(logger, "tables.swept", closed=n_tables)
            if time.monotonic() - last_rate_sweep >= RATE_SWEEP_INTERVAL_S:
                last_rate_sweep = time.monotonic()
                await _sweep_rate_counters(svc)
            today = datetime.now(UTC).date().isoformat()
            if swept_day != today:
                swept_day = today
                n = await asyncio.to_thread(svc.reports.sweep, svc.report_keep_days)
                if n:
                    log_event(logger, "reports.swept", removed=n, keep_days=svc.report_keep_days)
                n = await asyncio.to_thread(svc.tables.prune_done)
                if n:
                    log_event(logger, "tables.pruned", removed=n)
            if time.monotonic() - last_backup >= BACKUP_INTERVAL_S:
                last_backup = time.monotonic()
                await _upload_pending(svc)
            if time.monotonic() - last_prune >= PRUNE_INTERVAL_S:
                last_prune = time.monotonic()
                await _prune_cache(svc)
            await _maybe_dump_store(svc)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("ops loop step failed")
        await asyncio.sleep(OPS_INTERVAL_S)


def _upload_crash_log(server, uploads: set[asyncio.Task]) -> None:
    """The dead JVM's part of the engine log to the bucket, beside the park
    rather than before it (`SeatEngine.upload_log`, bounded, never raises).
    The segment is taken now: the restart below starts the next boot's."""
    segment = getattr(server, "log_segment", None)
    if segment is None:
        return
    task = asyncio.create_task(server.upload_log("crash", segment()), name="engine-log-upload")
    uploads.add(task)
    task.add_done_callback(uploads.discard)


async def _sweep_rate_counters(svc: Services) -> None:
    n = await asyncio.to_thread(svc.links.rate.sweep)
    if n:
        log_event(logger, "ratelimit.swept", removed=n)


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


async def _upload_pending(svc: Services) -> None:
    """The bucket's retry (archive.py): every stopped game whose `gen` is
    newer than its `stored_gen`, a couple at a time, each in a task of its
    own (`GameRegistry.upload_soon`). Rows from before the bucket have no
    `gen` and are `backup now`'s."""
    reg = svc.registry
    if reg.archive is None:
        return
    index = reg.archive.index
    seen = index.pending_seen
    now = time.monotonic()
    if seen is not None and seen[0] == index.version and not seen[2] and now - seen[1] < BACKUP_RECHECK_S:
        return  # nothing wrote a game's row since the last look found nothing to do
    version = index.version  # before the read: a write during it asks again next time
    todo = await asyncio.to_thread(reg.archive.pending, live=reg.live)
    index.pending_seen = (version, now, bool(todo))
    room = BACKUP_AT_ONCE - len(reg._uploading)
    for gid in todo:
        if room <= 0:
            break
        if gid in reg._uploading:
            continue
        reg.upload_soon(gid)
        room -= 1


async def _prune_cache(svc: Services) -> None:
    """The cache's retention (`GameArchive.prune`): finished games whose
    bucket copy is current, by age since last read and the size cap."""
    reg = svc.registry
    if reg.archive is None:
        return
    # Not a game this process still holds, even finished: its readers use
    # the session's stream and its directory as they are.
    r = await asyncio.to_thread(reg.archive.prune, lambda gid: gid in reg.games)
    if r["evicted"]:
        log_event(logger, "games.pruned", **r)


async def _maybe_dump_store(svc: Services) -> None:
    """The nightly store dump (store_dump.py), once a UTC day from its hour."""
    hour = store_dump.dump_hour()
    reg = svc.registry
    if hour is None or reg.archive is None:
        return
    now = datetime.now(UTC)
    if now.hour < hour:
        return
    today = now.date().isoformat()
    store = svc.flags.store
    doc = store.get("ops", "store_dump") or {}
    if doc.get("last") == today:
        return
    store.put("ops", "store_dump", {"last": today, "ts": time.time()})
    try:
        r = await asyncio.to_thread(store_dump.write, store, reg.archive.blobs, today)
    except Exception as exc:
        # Tried again tomorrow; the digest's day line is where a gap shows.
        log_event(logger, "store.dump_failed", logging.WARNING, date=today, error=repr(exc))
        return
    log_event(logger, "store.dumped", key=r["key"], documents=r["documents"], logs=r["logs"], bytes=r["bytes"])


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
    # Marked first, so a failure below waits for tomorrow instead of retrying every tick.
    svc.flags.store.put("ops", "digest", {**doc, "last": today, "ts": time.time()})
    m = await asyncio.to_thread(
        lambda: metrics(svc.registry.index, ledger().rows(), live_ids=set(svc.registry.games), days=2)
    )
    usage = await asyncio.to_thread(ledger().summary)
    health = await asyncio.to_thread(svc.health)
    now_alerts = alerts(health, usage)
    # Only when something broke (health.digest_news): a quiet day is marked
    # done and sends nothing.
    send, remember = digest_news(now_alerts, m["anomalies"], doc)
    svc.flags.store.put("ops", "digest", {"last": today, "ts": time.time(), **remember})
    if not send:
        log_event(logger, "digest.skipped", date=today)
        return
    text = digest_text(m, usage, now_alerts)
    await asyncio.to_thread(svc.links.sender.notify, owner_email(), f"Full Pod digest {today}", text)
    log_event(logger, "digest.sent", date=today, sender=svc.links.sender.kind)
