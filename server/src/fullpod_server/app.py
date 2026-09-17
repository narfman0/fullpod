"""The FastAPI app: build the shared services, run the lifespan (engine boot,
the ops loop) and the sign-in middleware, mount the routers and the web
client. Routes live in `routes/`, request state in `services.py`, guards in
`deps.py`."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from fullpod_server import oplog
from fullpod_server import reports as rp
from fullpod_server.auth import AccessTokens, Allowlist, MagicLinks, UserStore, owner_email
from fullpod_server.card_data import CardIndex
from fullpod_server.deck_gen import AIDeckStore
from fullpod_server.decks import DeckStore
from fullpod_server.deps import identity_or_none
from fullpod_server.flags import FlagStore
from fullpod_server.game import GameRegistry
from fullpod_server.gameplan import import_legacy_plans
from fullpod_server.health import digest_text, metrics, stuck_seconds
from fullpod_server.oplog import log_event
from fullpod_server.paths import data_path
from fullpod_server.precons import PreconStore
from fullpod_server.preprocess import provenance
from fullpod_server.printings import PrintingsCache
from fullpod_server.routes import admin, auth, cards, decks, games, reports, system, tables
from fullpod_server.seat_engine import engine_kind, seat_pin
from fullpod_server.services import Services
from fullpod_server.sweep import sweep_orphans
from fullpod_server.tables import TableStore
from fullpod_server.usage import ledger
from fullpod_server.xmage_launch import engine_pin

logger = logging.getLogger(__name__)
# The daily digest goes out at this UTC hour; "" disables it.
DIGEST_HOUR = os.environ.get("FULLPOD_DIGEST_HOUR", "8")
OPS_INTERVAL_S = float(os.environ.get("FULLPOD_OPS_INTERVAL_S", "5"))
GIT_SHA = os.environ.get("FULLPOD_GIT_SHA") or "dev"
# Seeded data never changes while the process runs; read its manifests once.
DATA_PROVENANCE = provenance()
# Closed problem reports are kept this long after their last change (0 = forever).
REPORT_KEEP_DAYS = int(os.environ.get("FULLPOD_REPORT_KEEP_DAYS", "90"))
# Optional: POST every report state change here (a consumer that wants events, not polling).
REPORT_WEBHOOK = os.environ.get("FULLPOD_REPORT_WEBHOOK", "").strip()

DATA_DIR = data_path("games")
WEB_DIST = Path(__file__).resolve().parents[3] / "web" / "dist"
# A seat whose last websocket dropped gets its decisions auto-passed after this
# many seconds, until it reconnects (tables: a dropped phone can't freeze the pod).
DISCONNECT_GRACE_S = float(os.environ.get("FULLPOD_DISCONNECT_GRACE_S", "90"))

# Everything under /api/ needs a session or a token, except these.
PUBLIC_API = ("/api/auth/", "/api/status", "/healthz")


def _init_sentry() -> None:
    """Optional: unhandled exceptions to Sentry when `FULLPOD_SENTRY_DSN` is set
    and the (optional) `sentry-sdk` is installed."""
    dsn = os.environ.get("FULLPOD_SENTRY_DSN", "").strip()
    if not dsn:
        return
    try:
        import sentry_sdk  # type: ignore[import-not-found]
    except ImportError:
        logger.warning("FULLPOD_SENTRY_DSN is set but sentry-sdk is not installed (pip install sentry-sdk)")
        return
    sentry_sdk.init(dsn=dsn, traces_sample_rate=0.0)


def build_services(*, engine: bool, driver_factory=None) -> Services:
    """The stores and the game registry, wired once. Module constants are read
    here — at construction — so a test that patches them first sees them."""
    registry = GameRegistry(data_dir=DATA_DIR)
    registry.engine_pin = seat_pin if engine_kind() == "seat" else engine_pin  # type: ignore[attr-defined]
    registry.driver_factory = driver_factory
    cards = CardIndex()
    registry.cards = cards
    tables = TableStore()
    # A finished or aborted game closes the table it was started from.
    registry.on_game_over = lambda game_id, _outcome: tables.finish_game(game_id)
    return Services(
        registry=registry,
        cards=cards,
        decks=DeckStore(),
        ai_decks=AIDeckStore(),
        precons=PreconStore(),
        printings=PrintingsCache(),
        users=UserStore(),
        allowlist=Allowlist(),
        links=MagicLinks(),
        tokens=AccessTokens(),
        tables=tables,
        flags=FlagStore(),
        engine=engine,
        engine_pin=seat_pin if engine_kind() == "seat" else engine_pin,
        git_sha=GIT_SHA,
        data_provenance=DATA_PROVENANCE,
        report_keep_days=REPORT_KEEP_DAYS,
        report_webhook=REPORT_WEBHOOK,
        disconnect_grace_s=DISCONNECT_GRACE_S,
    )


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
    text = digest_text(m, await asyncio.to_thread(ledger().summary))
    await asyncio.to_thread(svc.links.sender.notify, owner_email(), f"Full Pod digest {today}", text)
    log_event(logger, "digest.sent", date=today, sender=svc.links.sender.kind)


def _import_legacy(svc: Services) -> None:
    """Pre-storage-layer files → the document store, once (files are kept)."""
    n = {
        "decks": svc.decks.import_legacy_files(),
        "ai_decks": svc.ai_decks.import_legacy_files(),
        "gameplans": import_legacy_plans(),
        "usage": ledger().import_legacy_file(),
    }
    if any(n.values()):
        logger.info("Imported legacy files into the document store: %s", n)


def create_app(*, engine: bool = True, driver_factory=None) -> FastAPI:
    """`engine=False` + `driver_factory` are for tests: no JVM, a scripted driver."""
    oplog.configure()
    _init_sentry()
    if not owner_email():
        raise RuntimeError(
            "FULLPOD_OWNER_EMAIL is required: the owner account (sign in with it first; the magic link is in the log)"
        )
    svc = build_services(engine=engine, driver_factory=driver_factory)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Build the card index and import the user's decks (both cheap/idempotent).
        await asyncio.to_thread(svc.cards.build)
        await asyncio.to_thread(_import_legacy, svc)
        await asyncio.to_thread(svc.users.ensure_owner)
        with contextlib.suppress(Exception):
            imported = await asyncio.to_thread(svc.decks.import_user_mtg_decks)
            if imported:
                logger.info("Imported %d decks from ~/workspace/mtg/decks", imported)
        server = None
        boot: asyncio.Task | None = None
        if engine:
            await asyncio.to_thread(sweep_orphans)
            if engine_kind() == "seat":
                from fullpod_server.seat_engine import SeatEngine

                server = SeatEngine(data_dir=data_path("engine"))
            else:
                from fullpod_server.xmage_launch import XMageServer

                server = XMageServer(data_dir=data_path("engine"))
            svc.registry.xmage_server = server
            # Boot the engine in the background: uvicorn must listen within a
            # couple of seconds (Fly's proxy gives up on a cold machine after
            # ~8 s and serves 502s), while the JVM takes 30–45 s on shared CPU.
            # Until it's up, /api/status says "warming" and game creation says
            # 503; the lobby polls and shows the pill.
            boot = asyncio.create_task(server.start(), name="engine-boot")
            boot.add_done_callback(lambda t: t.exception() and logger.error("engine boot failed: %r", t.exception()))
        ops = asyncio.create_task(ops_loop(svc, server), name="ops")
        try:
            yield
        finally:
            ops.cancel()
            if boot is not None and not boot.done():
                boot.cancel()
                with contextlib.suppress(BaseException):
                    await boot
            await svc.registry.shutdown_all()
            if server is not None:
                await server.stop()

    app = FastAPI(title="Full Pod", lifespan=lifespan)
    app.state.services = svc
    # Kept for tests and scripts that reach for the registry directly.
    app.state.registry = svc.registry
    app.state.cards = svc.cards
    app.state.decks = svc.decks

    @app.middleware("http")
    async def require_session(request: Request, call_next):
        path = request.url.path
        if (
            path.startswith("/api/")
            and not path.startswith(PUBLIC_API)
            and identity_or_none(svc, request.cookies, request.headers) is None
        ):
            return JSONResponse({"detail": "sign in required"}, status_code=401)
        return await call_next(request)

    for r in (system, auth, admin, reports, cards, decks, games, tables):
        app.include_router(r.router)

    if WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

    return app


# What uvicorn serves (`fullpod_server.app:app`); tests build their own with create_app(engine=False).
app = create_app()
