"""The FastAPI app: build the shared services, run the lifespan (engine boot,
the ops loop) and the sign-in middleware, mount the routers and the web
client. Routes live in `routes/`, request state in `services.py`, guards in
`deps.py`."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from fullpod_server import blobs, oplog, prom
from fullpod_server.archive import GameArchive
from fullpod_server.auth import AccessTokens, MagicLinks, UserStore, owner_email, secret
from fullpod_server.body_limit import BodyLimit
from fullpod_server.card_data import CardIndex
from fullpod_server.changelog import ChangelogStore
from fullpod_server.deck_gen import AIDeckStore
from fullpod_server.decks import DeckStore
from fullpod_server.deps import user_or_none
from fullpod_server.flags import FlagStore
from fullpod_server.game import GameRegistry
from fullpod_server.gameplan import import_legacy_plans
from fullpod_server.games_index import GamesIndex
from fullpod_server.golden_decks import GoldenDeckStore
from fullpod_server.keepalive import Keepalive, keepalive_grace_s, keepalive_url
from fullpod_server.oplog import log_event
from fullpod_server.ops import ops_loop
from fullpod_server.paths import data_path
from fullpod_server.precons import PreconStore
from fullpod_server.preprocess import provenance
from fullpod_server.reports import ReportStore
from fullpod_server.review import import_legacy_reviews
from fullpod_server.routes import (
    admin,
    auth,
    cards,
    decks,
    game_socket,
    games,
    people,
    plans,
    reports,
    review,
    share,
    spectate,
    system,
    tables,
)
from fullpod_server.seat_engine import engine_pin
from fullpod_server.services import Services, version_stamp
from fullpod_server.social import FollowStore
from fullpod_server.sweep import sweep_leftovers, sweep_orphans, sweep_secret
from fullpod_server.tables import TableStore
from fullpod_server.token_art import TokenArtIndex
from fullpod_server.usage import ledger

logger = logging.getLogger(__name__)
# The daily digest goes out at this UTC hour; "" disables it.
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
# A connected seat whose decision has waited this long is "taking a while" to
# the others and the host may Skip it (docs/multiplayer-pods.md). Five minutes:
# a safe threshold for real play; the browser check sets it to seconds.
IDLE_SEAT_S = float(os.environ.get("FULLPOD_IDLE_SEAT_S", "300"))
# Games the box runs at once (docs/game-runtime.md "A full box"); 0 = no cap.
MAX_GAMES = int(os.environ.get("FULLPOD_MAX_GAMES", "3"))
# One person's share of it (docs/soft-launch-auth.md "Games per person"); 0 = no limit.
USER_MAX_GAMES = int(os.environ.get("FULLPOD_USER_MAX_GAMES", "2"))
USER_GAMES_PER_HOUR = int(os.environ.get("FULLPOD_USER_GAMES_PER_HOUR", "12"))
# One person's own model calls an hour, per kind (docs/credits.md "How often"); 0 = no limit.
USER_GENERATIONS_PER_HOUR = int(os.environ.get("FULLPOD_USER_GENERATIONS_PER_HOUR", "10"))

# Everything under /api/ needs a session or a token, except these.
# `/api/share/` is a public game's replay, no account required
# (docs/share-replays.md "Share links"); `/api/cards/by-name/` and
# `/api/tokens/art` are the card/token image lookups that same replay needs —
# card data carries no user info and is free to read (AGENTS.md legal bright
# lines). `/api/tokens/art` only ever returns the system default (oldest
# print); a signed-in viewer's own overrides come from `/api/me` and their
# deck, both of which stay behind the session. `/api/changelog` is release
# notes, public like `/api/status` (docs/changelog.md).
PUBLIC_API = (
    "/api/auth/",
    "/api/status",
    "/healthz",
    "/api/share/",
    "/api/cards/by-name/",
    "/api/tokens/art",
    "/api/changelog",
    "/api/plans",
    "/api/patreon/webhook",
)


def _init_sentry() -> None:
    """Unhandled exceptions and logged errors to Sentry when `FULLPOD_SENTRY_DSN`
    is set (docs/app-health.md "Sentry"). The release is the build's commit and
    the environment the box's host, so an event says which promotion and which
    box; no tracing, and nothing about the person beyond what the SDK's default
    (`send_default_pii` off) sends."""
    dsn = os.environ.get("FULLPOD_SENTRY_DSN", "").strip()
    if not dsn:
        return
    import sentry_sdk

    host = urlparse(os.environ.get("FULLPOD_PUBLIC_URL", "")).hostname
    sentry_sdk.init(
        dsn=dsn,
        release=version_stamp(GIT_SHA)["sha"],
        environment=host or "local",
        traces_sample_rate=0.0,
    )


def build_services(*, engine: bool, driver_factory=None) -> Services:
    """The stores and the game registry, wired once. Module constants are read
    here — at construction — so a test that patches them first sees them."""
    index = GamesIndex(DATA_DIR)
    # The bucket (BUCKET_NAME) or its directory stand-in (blobs.py).
    registry = GameRegistry(data_dir=DATA_DIR, index=index, archive=GameArchive(DATA_DIR, index, blobs.from_env()))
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
        golden=GoldenDeckStore(),
        precons=PreconStore(),
        changelog=ChangelogStore(),
        token_art=TokenArtIndex(),
        users=UserStore(),
        links=MagicLinks(),
        tokens=AccessTokens(),
        tables=tables,
        follows=FollowStore(),
        flags=FlagStore(),
        reports=ReportStore(),
        engine=engine,
        engine_pin=engine_pin,
        git_sha=GIT_SHA,
        data_provenance=DATA_PROVENANCE,
        report_keep_days=REPORT_KEEP_DAYS,
        report_webhook=REPORT_WEBHOOK,
        disconnect_grace_s=DISCONNECT_GRACE_S,
        idle_seat_s=IDLE_SEAT_S,
        max_games=MAX_GAMES,
        user_max_games=USER_MAX_GAMES,
        user_games_per_hour=USER_GAMES_PER_HOUR,
        user_generations_per_hour=USER_GENERATIONS_PER_HOUR,
        keepalive=Keepalive(url=keepalive_url(), grace_s=keepalive_grace_s()),
    )


def _import_legacy(svc: Services) -> None:
    """Pre-storage-layer files → the document store, once (files are kept)."""
    n = {
        "decks": svc.decks.import_legacy_files(),
        "ai_decks": svc.ai_decks.import_legacy_files(),
        "gameplans": import_legacy_plans(),
        "reviews": import_legacy_reviews(DATA_DIR),
        "usage": ledger().import_legacy_file(),
        "reports": svc.reports.import_legacy_files(DATA_DIR),
    }
    if any(n.values()):
        logger.info("Imported legacy files into the document store: %s", n)
    # The usage rollups, folded from the log once before any request asks,
    # and the ids the lobby filters open tables by (#132).
    ledger().ensure_rollups()
    svc.tables.backfill_ids()


def _backfill_games(svc: Services) -> dict:
    """The `games` index learns every game directory it doesn't know, and
    lets go of rows a dead process left running (games_index.py). The
    first boot after the index shipped indexes the whole box; every boot
    after finds nothing to do."""
    assert svc.registry.index is not None
    n = svc.registry.index.backfill(svc.registry.live)
    log_event(logger, "games_index.backfill", **n)
    return n


def create_app(*, engine: bool = True, driver_factory=None) -> FastAPI:
    """`engine=False` + `driver_factory` are for tests: no JVM, a scripted driver."""
    oplog.configure()
    _init_sentry()
    if not owner_email():
        raise RuntimeError(
            "FULLPOD_OWNER_EMAIL is required: the owner account (sign in with it first; the magic link is in the log)"
        )
    if os.environ.get("RESEND_API_KEY", "").strip() and not os.environ.get("FULLPOD_PUBLIC_URL", "").strip():
        raise RuntimeError(
            "FULLPOD_PUBLIC_URL is required when RESEND_API_KEY is set: emailed sign-in links are built from it, "
            "never from the request's Host header"
        )
    secret()  # at start, not on the first sign-in: a network store without FULLPOD_SECRET refuses here
    svc = build_services(engine=engine, driver_factory=driver_factory)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Build the card index and import the user's decks (both cheap/idempotent).
        await asyncio.to_thread(svc.cards.build)
        await asyncio.to_thread(_import_legacy, svc)
        await asyncio.to_thread(svc.users.ensure_owner)
        await asyncio.to_thread(sweep_secret)
        # In the background: the first run reads every stream on the box,
        # and uvicorn must listen within seconds (the engine boot below).
        # The test app (no engine) waits for it: its tests read the index at once.
        backfill = asyncio.create_task(asyncio.to_thread(_backfill_games, svc), name="games-backfill")
        backfill.add_done_callback(
            lambda t: t.cancelled() or t.exception() is None or logger.error("games backfill failed: %r", t.exception())
        )
        if not engine:
            await asyncio.wait([backfill])
        with contextlib.suppress(Exception):
            imported = await asyncio.to_thread(svc.decks.import_user_mtg_decks)
            if imported:
                logger.info("Imported %d decks from ~/workspace/mtg/decks", imported)
        server = None
        boot: asyncio.Task | None = None
        if engine:
            from fullpod_server.seat_engine import SeatEngine

            await asyncio.to_thread(sweep_orphans)
            await asyncio.to_thread(sweep_leftovers)
            # The engine's log goes to the same bucket as the games.
            archive = svc.registry.archive
            server = SeatEngine(data_dir=data_path("engine"), blobs=archive.blobs if archive else blobs.from_env())
            svc.registry.xmage_server = server
            # Boot the engine in the background: uvicorn must listen within a
            # couple of seconds (Fly's proxy gives up on a cold machine after
            # ~8 s and serves 502s), while the JVM takes 30–45 s on shared CPU.
            # Until it's up, /api/status says "warming" and game creation says
            # 503; the lobby polls and shows the pill.
            boot = asyncio.create_task(server.start(), name="engine-boot")
            boot.add_done_callback(lambda t: t.exception() and logger.error("engine boot failed: %r", t.exception()))
        ops = asyncio.create_task(ops_loop(svc, server), name="ops")
        # Saturation as a time series, on a port of its own (docs/app-health.md).
        scrape = await prom.serve(svc) if prom.METRICS_PORT else None
        try:
            yield
        finally:
            ops.cancel()
            if scrape is not None:
                scrape.close()
            # The box is going down anyway; holding it up now would only
            # leave a task behind for the parking to trip over.
            await svc.keepalive.release()
            if boot is not None and not boot.done():
                boot.cancel()
                with contextlib.suppress(BaseException):
                    await boot
            # Parks every game and uploads each one, all inside its 20 s bound.
            await svc.registry.shutdown_all()
            if svc.registry.archive is not None:
                svc.registry.archive.close()
            if server is not None:
                await server.stop()
                # After the park, not inside its bound: the log then has the
                # park's lines too, and the upload has a bound of its own.
                await server.upload_log("park")

    app = FastAPI(title="Full Pod", lifespan=lifespan)
    app.state.services = svc
    # Kept for tests and scripts that reach for the registry directly.
    app.state.registry = svc.registry
    app.state.cards = svc.cards
    app.state.decks = svc.decks

    @app.middleware("http")
    async def require_session(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and not path.startswith(PUBLIC_API):
            user = user_or_none(svc, request.cookies, request.headers)
            if user is None:
                return JSONResponse({"detail": "sign in required"}, status_code=401)
            # The route's `Ident` reads it from here (deps.request_user): one
            # read of the person's row per request, not one per check.
            request.state.user = user
        return await call_next(request)

    # Added last, so outermost: a body over the cap is refused before sign-in
    # or any route reads it (`body_limit.py`).
    app.add_middleware(BodyLimit)

    for r in (
        system,
        auth,
        admin,
        reports,
        cards,
        decks,
        games,
        game_socket,
        tables,
        people,
        share,
        spectate,
        review,
        plans,
    ):
        app.include_router(r.router)

    if WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

    return app


# What uvicorn serves (`fullpod_server.app:app`); tests build their own with create_app(engine=False).
app = create_app()
