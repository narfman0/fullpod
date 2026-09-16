"""FastAPI app: cards, decks, game creation, event-stream websocket, web client."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from fullpod_server import oplog
from fullpod_server import reports as rp
from fullpod_server.auth import (
    OWNER_ID,
    PASSWORD_MIN,
    SESSION_COOKIE,
    SESSION_DAYS,
    AccessTokens,
    Allowlist,
    Identity,
    MagicLinks,
    PasteSender,
    UserStore,
    check_password,
    make_cookie,
    owner_email,
    read_cookie,
    user_budgets,
)
from fullpod_server.card_data import CardIndex
from fullpod_server.deck_gen import AIDeckStore, as_engine_deck, generate_ai_deck
from fullpod_server.decks import (
    Deck,
    DeckCard,
    DeckStore,
    canonicalize,
    parse_decklist,
    to_dck,
    validate,
)
from fullpod_server.features import anthropic_api_key, features, llm_enabled
from fullpod_server.flags import FlagStore
from fullpod_server.game import GameRegistry
from fullpod_server.game_config import normalize_game_config
from fullpod_server.gameplan import import_legacy_plans
from fullpod_server.health import (
    alerts,
    digest_text,
    health,
    metrics,
    stuck_seconds,
)
from fullpod_server.history import (
    TURN_RE,
    delete_game_dir,
    list_games,
    resume_state,
    spend_by_game,
    summarize_game,
)
from fullpod_server.oplog import log_event
from fullpod_server.paths import data_path
from fullpod_server.precons import PreconStore
from fullpod_server.preprocess import provenance
from fullpod_server.printings import PrintingsCache, resolve_printing_images
from fullpod_server.sweep import sweep_orphans
from fullpod_server.tables import TableStore, public_view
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


def create_app(*, engine: bool = True, driver_factory=None) -> FastAPI:
    """`engine=False` + `driver_factory` are for tests: no JVM, a scripted driver."""
    oplog.configure()
    _init_sentry()
    if not owner_email():
        raise RuntimeError(
            "FULLPOD_OWNER_EMAIL is required: the owner account (sign in with it first; the magic link is in the log)"
        )
    registry = GameRegistry(data_dir=DATA_DIR)
    registry.driver_factory = driver_factory
    cards = CardIndex()
    decks = DeckStore()
    ai_decks_store = AIDeckStore()
    precons = PreconStore()
    printings = PrintingsCache()
    users = UserStore()
    allowlist = Allowlist()
    links = MagicLinks()
    tokens = AccessTokens()
    tables = TableStore()
    flags = FlagStore()
    registry.cards = cards

    def maintenance() -> bool:
        return flags.enabled("maintenance")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Build the card index and import the user's decks (both cheap/idempotent).
        await asyncio.to_thread(cards.build)
        await asyncio.to_thread(_import_legacy)
        await asyncio.to_thread(users.ensure_owner)
        with contextlib.suppress(Exception):
            imported = await asyncio.to_thread(decks.import_user_mtg_decks)
            if imported:
                logger.info("Imported %d decks from ~/workspace/mtg/decks", imported)
        if engine:
            from fullpod_server.xmage_launch import XMageServer

            await asyncio.to_thread(sweep_orphans)
            server = XMageServer(data_dir=data_path("engine"))
            registry.xmage_server = server
            # Boot the engine in the background: uvicorn must listen within a
            # couple of seconds (Fly's proxy gives up on a cold machine after
            # ~8 s and serves 502s), while the JVM takes 30–45 s on shared CPU.
            # Until it's up, /api/status says "warming" and game creation says
            # 503; the lobby polls and shows the pill.
            boot = asyncio.create_task(server.start(), name="engine-boot")
            boot.add_done_callback(lambda t: t.exception() and logger.error("engine boot failed: %r", t.exception()))
            ops = asyncio.create_task(_ops_loop(server), name="ops")
            try:
                yield
            finally:
                ops.cancel()
                if not boot.done():
                    boot.cancel()
                    with contextlib.suppress(BaseException):
                        await boot
                await registry.shutdown_all()
                await server.stop()
        else:
            ops = asyncio.create_task(_ops_loop(None), name="ops")
            try:
                yield
            finally:
                ops.cancel()
                await registry.shutdown_all()

    async def _ops_loop(server) -> None:
        """Background housekeeping (docs/app-health.md): the engine watchdog,
        the stuck-game detector, the daily digest. Every step is guarded so
        one failure can't stop the others."""
        restart_failures = 0
        while True:
            try:
                if server is not None and server.exited and not server.starting:
                    log_event(logger, "engine.exited", logging.ERROR, returncode=server.info()["returncode"])
                    n = await registry.abort_all("The game engine crashed — it is being restarted; start a new game")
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
                await _flag_stuck_games()
                await _maybe_send_digest()
                await _maybe_sweep_reports()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("ops loop step failed")
            await asyncio.sleep(OPS_INTERVAL_S)

    async def _flag_stuck_games() -> None:
        """A quiet running game that isn't waiting on a person gets one `error`
        event (so the log and the health page show it) — the game itself is
        left alone; the person can still leave it."""
        now = time.time()
        for game in registry.running():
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

    async def _maybe_sweep_reports() -> None:
        today = datetime.now(UTC).date().isoformat()
        if _swept.get("day") == today:
            return
        _swept["day"] = today
        n = await asyncio.to_thread(rp.sweep_reports, registry.data_dir, REPORT_KEEP_DAYS)
        if n:
            log_event(logger, "reports.swept", removed=n, keep_days=REPORT_KEEP_DAYS)

    _swept: dict[str, str] = {}

    async def _maybe_send_digest() -> None:
        if not DIGEST_HOUR.strip():
            return
        now = datetime.now(UTC)
        if now.hour < int(DIGEST_HOUR):
            return
        today = now.date().isoformat()
        doc = flags.store.get("ops", "digest") or {}
        if doc.get("last") == today:
            return
        flags.store.put("ops", "digest", {"last": today, "ts": time.time()})
        m = await asyncio.to_thread(metrics, registry.data_dir, ledger().rows(), live_ids=set(registry.games), days=2)
        text = digest_text(m, await asyncio.to_thread(ledger().summary))
        await asyncio.to_thread(links.sender.notify, owner_email(), f"Full Pod digest {today}", text)
        log_event(logger, "digest.sent", date=today, sender=links.sender.kind)

    def _import_legacy() -> None:
        """Pre-storage-layer files → the document store, once (files are kept)."""
        n = {
            "decks": decks.import_legacy_files(),
            "ai_decks": ai_decks_store.import_legacy_files(),
            "gameplans": import_legacy_plans(),
            "usage": ledger().import_legacy_file(),
        }
        if any(n.values()):
            logger.info("Imported legacy files into the document store: %s", n)

    app = FastAPI(title="Full Pod", lifespan=lifespan)
    app.state.registry = registry
    app.state.cards = cards
    app.state.decks = decks

    # ---- Identity ----
    PUBLIC_API = ("/api/auth/", "/api/status", "/healthz")

    def _identity_from_cookies(cookies: dict, headers: Mapping[str, str] | None = None) -> Identity | None:
        """None = not signed in. A personal access token (`Authorization:
        Bearer fp_…`, docs/soft-launch-auth.md) is the user exactly as the
        cookie would be; it wins when both are present."""
        user_id = None
        auth = (headers or {}).get("authorization") or ""
        if auth.lower().startswith("bearer "):
            user_id = tokens.resolve(auth[7:].strip())
            if user_id is None:
                return None
        else:
            user_id = read_cookie(cookies.get(SESSION_COOKIE))
        user = users.get(user_id) if user_id else None
        if user is None:
            return None
        users.touch(user_id)
        return Identity(
            user_id=user["user_id"],
            name=user.get("name") or "",
            role=user.get("role", "friend"),
            email=user.get("email", ""),
            plan=user.get("plan") or ("pro" if user.get("role") == "owner" else "free"),
        )

    def identity(request: Request) -> Identity:
        ident = _identity_from_cookies(request.cookies, request.headers)
        if ident is None:
            raise HTTPException(401, "sign in required")
        return ident

    def _llm_allowed(ident: Identity) -> bool:
        """LLM opponents/generation for this account: the server switch AND the plan."""
        return llm_enabled() and ident.llm_plan

    def _require_llm(ident: Identity) -> None:
        if not llm_enabled():
            raise HTTPException(503, "LLM opponents are disabled on this server (no ANTHROPIC_API_KEY)")
        if not ident.llm_plan:
            raise HTTPException(403, "LLM opponents are part of the paid plan — ask the host to upgrade your account")

    def owner_only(ident: Identity = Depends(identity)) -> Identity:
        if not ident.is_owner:
            raise HTTPException(403, "owner only")
        return ident

    @app.middleware("http")
    async def require_session(request: Request, call_next):
        path = request.url.path
        if (
            path.startswith("/api/")
            and not path.startswith(PUBLIC_API)
            and _identity_from_cookies(request.cookies, request.headers) is None
        ):
            return JSONResponse({"detail": "sign in required"}, status_code=401)
        return await call_next(request)

    def _public_url(request: Request) -> str:
        return (
            os.environ.get("FULLPOD_PUBLIC_URL")
            or f"{request.url.scheme}://{request.headers.get('host', request.url.netloc)}"
        )

    def _set_cookie(resp: Response, name: str, value: str, request: Request, days: int) -> None:
        resp.set_cookie(
            name,
            value,
            max_age=days * 86400,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
            path="/",
        )

    @app.get("/api/me")
    async def me(request: Request) -> Response:
        ident = _identity_from_cookies(request.cookies, request.headers)
        if ident is None:
            raise HTTPException(401, "sign in required")
        daily, monthly = user_budgets()
        spend = (
            await asyncio.to_thread(ledger().user_summary, ident.user_id)
            if llm_enabled()
            else {"today_usd": 0.0, "month_usd": 0.0}
        )
        body = {
            "user_id": ident.user_id,
            "name": ident.name,
            "role": ident.role,
            "email": ident.email,
            "budget": None if ident.is_owner else {"daily_usd": daily, "monthly_usd": monthly, **spend},
            "plan": "owner" if ident.is_owner else ident.plan,
            "llm_allowed": _llm_allowed(ident),
            "has_password": bool((users.get(ident.user_id) or {}).get("password")),
        }
        return JSONResponse(body)

    @app.post("/api/me")
    async def rename_me(payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        user = users.rename(ident.user_id, str(payload.get("name") or ""))
        return JSONResponse({"name": (user or {}).get("name", "")})

    @app.post("/api/auth/request")
    async def auth_request(payload: dict, request: Request) -> JSONResponse:
        ip = request.client.host if request.client else "?"
        email = str(payload.get("email") or "")
        if flags.enabled("open_signin"):
            user = await asyncio.to_thread(links.open_signin, email, ip, allowlist, users)
            if user is None:
                raise HTTPException(400, "enter a valid email")
            resp = JSONResponse({"ok": True, "signed_in": True})
            _set_cookie(resp, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
            return resp
        return JSONResponse(await asyncio.to_thread(links.request, email, ip, _public_url(request), allowlist))

    @app.get("/auth/verify")
    async def auth_verify(token: str, request: Request) -> Response:
        email = links.verify(token)
        if not email:
            return RedirectResponse("/#login?error=expired", status_code=302)
        user = users.upsert_by_email(email)
        resp = RedirectResponse("/", status_code=302)
        _set_cookie(resp, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
        return resp

    @app.post("/api/auth/password")
    async def auth_password(payload: dict, request: Request) -> Response:
        """Password sign-in — additive to magic links (which remain the
        account-creation and forgot-password path). Uniform 401 whether the
        email is unknown or the password wrong; rate-limited like links."""
        ip = request.client.host if request.client else "?"
        email = str(payload.get("email") or "").strip().lower()
        password = str(payload.get("password") or "")
        if links.limited(f"pw:{email}", 10, 15 * 60) or links.limited(f"pwip:{ip}", 30, 3600):
            raise HTTPException(429, "too many attempts — wait a bit or use a sign-in link")
        user = await asyncio.to_thread(users.by_email, email)
        if user is None or not await asyncio.to_thread(check_password, password, user.get("password")):
            raise HTTPException(401, "wrong email or password")
        users.touch(user["user_id"])
        resp = JSONResponse({"ok": True, "signed_in": True})
        _set_cookie(resp, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
        return resp

    @app.post("/api/me/password")
    async def set_password(payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        """Set, change, or clear ("" ) the signed-in user's password. Changing
        or clearing an existing one requires `current` (a session cookie alone
        shouldn't be enough to lock the account's owner out). Forgot it? A
        magic link signs in without it; then set a new one here."""
        new_password = str(payload.get("password") or "")
        existing = (users.get(ident.user_id) or {}).get("password")
        if existing and not check_password(str(payload.get("current") or ""), existing):
            raise HTTPException(403, "current password is wrong")
        if new_password and len(new_password) < PASSWORD_MIN:
            raise HTTPException(400, f"password must be at least {PASSWORD_MIN} characters")
        users.set_password(ident.user_id, new_password or None)
        return JSONResponse({"ok": True, "has_password": bool(new_password)})

    # ---- personal access tokens (headless clients) ----
    @app.get("/api/auth/tokens")
    async def list_tokens(ident: Identity = Depends(identity)) -> JSONResponse:
        return JSONResponse({"tokens": await asyncio.to_thread(tokens.list, ident.user_id)})

    @app.post("/api/auth/tokens")
    async def create_token(payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        """Mint a token for scripts and CI: shown once, stored hashed. Sent as
        `Authorization: Bearer` it is this account wherever the cookie is."""
        raw, rec = await asyncio.to_thread(tokens.create, ident.user_id, str(payload.get("label") or ""))
        log_event(logger, "token.created", user=ident.user_id, token=rec["id"], label=rec["label"])
        return JSONResponse({"token": raw, **rec})

    @app.delete("/api/auth/tokens/{token_id}")
    async def revoke_token(token_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        if not await asyncio.to_thread(tokens.revoke, ident.user_id, token_id):
            raise HTTPException(404, "unknown token")
        log_event(logger, "token.revoked", user=ident.user_id, token=token_id)
        return JSONResponse({"ok": True})

    @app.post("/api/auth/logout")
    async def auth_logout() -> Response:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    # ---- Owner admin ----
    @app.get("/api/admin/flags")
    async def admin_flags(_: Identity = Depends(owner_only)) -> JSONResponse:
        return JSONResponse({"flags": flags.list()})

    @app.post("/api/admin/flags/{key}")
    async def admin_set_flag(key: str, payload: dict, ident: Identity = Depends(owner_only)) -> JSONResponse:
        try:
            return JSONResponse(flags.set(key, bool(payload.get("enabled")), by=ident.email or ident.user_id))
        except KeyError:
            raise HTTPException(404, f"unknown flag {key!r}") from None

    @app.get("/api/admin/allowlist")
    async def admin_allowlist(_: Identity = Depends(owner_only)) -> JSONResponse:
        return JSONResponse({"emails": allowlist.emails()})

    @app.post("/api/admin/allowlist")
    async def admin_allow(payload: dict, _: Identity = Depends(owner_only)) -> JSONResponse:
        email = str(payload.get("email") or "").strip().lower()
        if "@" not in email:
            raise HTTPException(400, "email required")
        return JSONResponse({"emails": allowlist.add(email)})

    @app.delete("/api/admin/allowlist/{email}")
    async def admin_disallow(email: str, _: Identity = Depends(owner_only)) -> JSONResponse:
        return JSONResponse({"emails": allowlist.remove(email)})

    @app.post("/api/admin/users/{user_id}/plan")
    async def admin_set_plan(user_id: str, payload: dict, _: Identity = Depends(owner_only)) -> JSONResponse:
        plan = str(payload.get("plan") or "").lower()
        try:
            user = users.set_plan(user_id, plan)
        except AssertionError as exc:
            raise HTTPException(400, str(exc)) from exc
        if user is None:
            raise HTTPException(404, "unknown user")
        return JSONResponse({"user_id": user_id, "plan": user["plan"]})

    @app.get("/api/admin/pending-links")
    async def admin_pending(_: Identity = Depends(owner_only)) -> JSONResponse:
        sender = links.sender
        return JSONResponse(
            {"links": sender.pending() if isinstance(sender, PasteSender) else [], "sender": sender.kind}
        )

    @app.get("/api/admin/users")
    async def admin_users(_: Identity = Depends(owner_only)) -> JSONResponse:
        spend = (await asyncio.to_thread(ledger().summary))["by_user"] if llm_enabled() else {}
        rows = [
            {
                **{k: v for k, v in u.items() if k != "password"},
                "plan": u.get("plan") or ("pro" if u.get("role") == "owner" else "free"),
                "total_usd": spend.get(u["user_id"], 0.0),
                **ledger().user_summary(u["user_id"]),
            }
            for u in users.list()
        ]
        return JSONResponse({"users": rows})

    @app.get("/api/admin/requests")
    async def admin_requests(_: Identity = Depends(owner_only)) -> JSONResponse:
        return JSONResponse({"requests": links.store.rows("access_requests")[-200:]})

    # ---- Owner health (docs/app-health.md) ----
    def _health() -> dict:
        server = registry.xmage_server
        info = server.info() if server is not None and hasattr(server, "info") else None
        st = _status()
        return health(registry, engine_info=info, engine_state=st["engine"], ledger_rows=ledger().rows()) | {
            "version": st["version"]
        }

    @app.get("/api/admin/health")
    async def admin_health(_: Identity = Depends(owner_only)) -> JSONResponse:
        h = await asyncio.to_thread(_health)
        usage = await asyncio.to_thread(ledger().summary) if llm_enabled() else {}
        sender = links.sender
        return JSONResponse(
            {
                **h,
                "alerts": alerts(h, usage),
                "usage": usage,
                "notices": sender.notices() if isinstance(sender, PasteSender) else [],
            }
        )

    @app.get("/api/admin/metrics")
    async def admin_metrics(days: int = 14, _: Identity = Depends(owner_only)) -> JSONResponse:
        rows = ledger().rows()
        return JSONResponse(
            await asyncio.to_thread(
                metrics, registry.data_dir, rows, live_ids=set(registry.games), days=max(1, min(days, 90))
            )
        )

    @app.get("/api/admin/alerts")
    async def admin_alerts(_: Identity = Depends(owner_only)) -> JSONResponse:
        """The lobby banner for the owner: cheap enough to poll."""
        h = await asyncio.to_thread(_health)
        usage = await asyncio.to_thread(ledger().summary) if llm_enabled() else {}
        return JSONResponse({"alerts": alerts(h, usage)})

    @app.get("/api/admin/reports")
    async def admin_reports(_: Identity = Depends(owner_only)) -> JSONResponse:
        return JSONResponse({"reports": await asyncio.to_thread(rp.list_reports, registry.data_dir)})

    @app.get("/api/admin/reports/{report_id}")
    async def admin_report(report_id: str, _: Identity = Depends(owner_only)) -> JSONResponse:
        rec = await asyncio.to_thread(rp.load_report, registry.data_dir, report_id)
        if rec is None:
            raise HTTPException(404, "unknown report")
        return JSONResponse(rec)

    @app.get("/api/admin/reports/{game_id}/{report_id}")
    async def admin_report_legacy(game_id: str, report_id: str, _: Identity = Depends(owner_only)) -> JSONResponse:
        """Reports filed before 2026-09-16 live under their game's dir."""
        rec = await asyncio.to_thread(rp.load_report, registry.data_dir, report_id, game_id)
        if rec is None:
            raise HTTPException(404, "unknown report")
        return JSONResponse(rec)

    # ---- the report queue: the seam a consumer works through (docs/app-health.md) ----
    async def _after_state_change(rec: dict, request: Request) -> None:
        """Tell the reporter (on_dev / fixed) and the webhook; never fail the request."""
        msg = rp.reporter_message(rec, _public_url(request))
        if msg is not None:
            user = users.get(str(rec.get("user_id") or ""))
            email = (user or {}).get("email")
            if email:
                try:
                    await asyncio.to_thread(links.sender.notify, email, *msg)
                except Exception:
                    logger.exception("report notice failed (%s)", rec["id"])
        if REPORT_WEBHOOK:
            await asyncio.to_thread(rp.post_webhook, REPORT_WEBHOOK, rec)

    def _report_or_404(rec: dict | None) -> dict:
        if rec is None:
            raise HTTPException(404, "unknown report")
        return rec

    @app.get("/api/reports")
    async def report_queue(state: str = "new", limit: int = 50, _: Identity = Depends(owner_only)) -> JSONResponse:
        """The work queue, oldest first, each item with its full capture."""
        if state not in rp.STATES:
            raise HTTPException(400, f"state must be one of {', '.join(rp.STATES)}")
        rows = await asyncio.to_thread(rp.queue, registry.data_dir, state, max(1, min(limit, 200)))
        return JSONResponse({"reports": rows})

    @app.get("/api/reports/mine")
    async def my_reports(ident: Identity = Depends(identity)) -> JSONResponse:
        rows = await asyncio.to_thread(rp.list_reports, registry.data_dir, 100, user_id=ident.user_id)
        return JSONResponse({"reports": rows})

    @app.get("/api/reports/{report_id}")
    async def get_report(report_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        rec = _report_or_404(await asyncio.to_thread(rp.load_report, registry.data_dir, report_id))
        if not ident.is_owner and rec.get("user_id") != ident.user_id:
            raise HTTPException(404, "unknown report")
        return JSONResponse(rec)

    @app.patch("/api/reports/{report_id}")
    async def patch_report(
        report_id: str, payload: dict, request: Request, ident: Identity = Depends(owner_only)
    ) -> JSONResponse:
        """state / labels / external_ref. Transitions are validated (no
        `fixed` from `new`), timestamped and logged as `report.state`."""
        labels = payload.get("labels")
        ref = payload.get("external_ref")
        rec = None
        if labels is not None or ref is not None:
            rec = _report_or_404(
                await asyncio.to_thread(
                    rp.patch,
                    registry.data_dir,
                    report_id,
                    labels=[str(x) for x in labels] if isinstance(labels, list) else None,
                    external_ref=str(ref) if ref is not None else None,
                )
            )
        state = payload.get("state")
        if state is not None:
            try:
                rec = _report_or_404(
                    await asyncio.to_thread(rp.set_state, registry.data_dir, report_id, str(state), by=ident.user_id)
                )
            except rp.Transition as e:
                raise HTTPException(409, str(e)) from e
            await _after_state_change(rec, request)
        if rec is None:
            rec = _report_or_404(await asyncio.to_thread(rp.load_report, registry.data_dir, report_id))
        return JSONResponse(rp.summary(rec))

    @app.post("/api/reports/{report_id}/notes")
    async def add_report_note(report_id: str, payload: dict, ident: Identity = Depends(owner_only)) -> JSONResponse:
        text = str(payload.get("text") or "")
        if not text.strip():
            raise HTTPException(400, "text required")
        rec = _report_or_404(
            await asyncio.to_thread(rp.add_note, registry.data_dir, report_id, author=ident.user_id, text=text)
        )
        return JSONResponse(rp.summary(rec))

    @app.post("/api/reports/{report_id}/approve")
    async def approve_report(
        report_id: str, payload: dict, request: Request, ident: Identity = Depends(owner_only)
    ) -> JSONResponse:
        """The owner's one action: approved, with `ship` = also push to dev."""
        try:
            rec = _report_or_404(
                await asyncio.to_thread(
                    rp.set_state,
                    registry.data_dir,
                    report_id,
                    "approved",
                    by=ident.user_id,
                    ship=bool(payload.get("ship")),
                )
            )
        except rp.Transition as e:
            raise HTTPException(409, str(e)) from e
        await _after_state_change(rec, request)
        return JSONResponse(rp.summary(rec))

    @app.post("/api/reports/{report_id}/verify")
    async def verify_report(
        report_id: str, payload: dict, request: Request, ident: Identity = Depends(identity)
    ) -> JSONResponse:
        """The reporter's answer to "test this": fixed, or back to new with why."""
        rec = _report_or_404(await asyncio.to_thread(rp.load_report, registry.data_dir, report_id))
        if not ident.is_owner and rec.get("user_id") != ident.user_id:
            raise HTTPException(404, "unknown report")
        try:
            rec = _report_or_404(
                await asyncio.to_thread(
                    rp.verify,
                    registry.data_dir,
                    report_id,
                    worked=bool(payload.get("worked")),
                    by=ident.user_id,
                    note=str(payload.get("note") or ""),
                )
            )
        except rp.Transition as e:
            raise HTTPException(409, str(e)) from e
        await _after_state_change(rec, request)
        return JSONResponse(rp.summary(rec))

    @app.post("/api/reports")
    async def report_problem(payload: dict, request: Request, ident: Identity = Depends(identity)) -> JSONResponse:
        """Report a problem (in game, from History) or an idea (no game): the
        server captures the step the reporter was on, the recent events, the
        pending decision and the game's provenance so the report reproduces
        itself and outlives the game's logs (docs/app-health.md)."""
        game_id = str(payload.get("game_id") or "") or None
        game = registry.get(game_id) if game_id else None
        game_dir: Path | None = None
        all_events: list[dict] = []
        pending: list[dict] = []
        if game is not None:
            if not ident.is_owner and ident.user_id not in game.seat_people().values() and game.owner != ident.user_id:
                raise HTTPException(404, "unknown game")
            all_events = [e.to_dict() for e in game.stream.snapshot()]
            pending = [
                {"request_id": rid, "seat": seat}
                for rid, seat in game.router._seats.items()
                if not game.router._pending[rid].done()
            ]
            game_dir = registry.data_dir / game_id
        elif game_id:
            _history_visible(game_id, ident)
            game_dir = registry.data_dir / game_id
            all_events = await asyncio.to_thread(_load_events, game_id)
        # The window ends at the step the reporter was looking at (a replay
        # scrubbed back, a report filed after the fact), else at the end.
        step = rp.report_step(payload)
        seq = step.get("event_seq")
        if isinstance(seq, int):
            upto = [e for e in all_events if int(e.get("seq", -1)) <= seq]
            events = (upto or all_events)[-50:]
        else:
            events = all_events[-50:]
        cards = payload.get("cards")
        console = payload.get("console")
        rec = await asyncio.to_thread(
            rp.save_report,
            registry.data_dir,
            game_id=game_id,
            user_id=ident.user_id,
            reporter=ident.name or (ident.email or "").split("@")[0] or ident.user_id,
            seat=str(payload.get("seat") or "") or None,
            note=str(payload.get("note") or ""),
            expected=str(payload.get("expected") or ""),
            category=str(payload.get("category") or ""),
            cards=[str(c) for c in cards] if isinstance(cards, list) else None,
            step=step,
            events=events,
            pending=pending,
            provenance=rp.report_provenance(all_events, game_dir) if game_id else None,
            console=[str(x) for x in console] if isinstance(console, list) else None,
            client=request.headers.get("user-agent", ""),
        )
        log_event(
            logger,
            "report.filed",
            logging.WARNING,
            game_id=game_id,
            user=ident.user_id,
            report_id=rec["id"],
            category=rec["category"],
            note=rec["note"][:200],
        )
        return JSONResponse({"id": rec["id"], "game_id": game_id, "events": len(events)})

    # ---- Status / health ----
    def _status() -> dict:
        server = registry.xmage_server
        if not engine:
            engine_state = "off"
        elif server is not None and getattr(server, "starting", False):
            engine_state = "warming"  # the lifespan is booting it in the background
        elif server is None or not getattr(server, "running", False):
            engine_state = "down"
        else:
            pool = getattr(server, "pool", None)
            engine_state = "ready" if pool is None or pool.ready else "warming"
        running = sum(1 for g in registry.games.values() if g.task is None or not g.task.done())
        return {
            "features": {**features(), **flags.public()},
            "engine": engine_state,
            "games_running": running,
            # Deploy drift (docs/deploy-fly.md §8): the commit this build came
            # from (stamped by deploy.sh; "dev" when running from a checkout)
            # and the engine pin, so "is my fix on the box?" has an answer.
            "version": {"sha": GIT_SHA, "engine_pin": engine_pin(), "data": DATA_PROVENANCE},
        }

    async def _await_engine(timeout: float = 150.0) -> None:
        """Hold a game-start request while the engine finishes booting (cold
        wake after auto-stop) instead of bouncing it: the client's "Starting…"
        becomes the wait. 503 only if it is down or takes far too long."""
        if not engine:
            return
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            state = _status()["engine"]
            if state == "ready":
                return
            if state == "down":
                raise HTTPException(503, "The game engine is down — a restart is on its way; try again shortly")
            if asyncio.get_running_loop().time() > deadline:
                raise HTTPException(503, "The game engine is taking unusually long to warm up — try again in a minute")
            await asyncio.sleep(1.0)

    @app.get("/api/status")
    async def status() -> JSONResponse:
        return JSONResponse(_status())

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        """Liveness for the platform check, not engine readiness.

        200 while the pool is still filling ("warming"): the app serves the
        lobby fine, and the client polls /api/status for the "Warming up the
        engine…" pill. Failing the check during warmup only makes the proxy
        serve errors to a box that is coming up — and Fly clamps our 180s
        grace period to 60s, which a cold start can get close to. 503 is
        reserved for "down": the engine process is gone, which a restart may
        actually fix.
        """
        s = _status()
        return JSONResponse(s, status_code=503 if s["engine"] == "down" else 200)

    # ---- Cards ----
    @app.get("/api/cards/search")
    async def search_cards(q: str, limit: int = 30) -> JSONResponse:
        results = await asyncio.to_thread(cards.search, q, min(limit, 100))
        return JSONResponse({"cards": results})

    @app.get("/api/cards/by-name/{name:path}")
    async def card_by_name(name: str) -> JSONResponse:
        card = await asyncio.to_thread(cards.get, name)
        if card is None:
            raise HTTPException(404, f"card not found: {name}")
        return JSONResponse(card)

    @app.get("/api/cards/{oracle_id}/printings")
    async def card_printings(oracle_id: str) -> JSONResponse:
        try:
            rows = await asyncio.to_thread(printings.get, oracle_id)
        except AssertionError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(502, f"Scryfall unavailable: {exc}") from exc
        return JSONResponse({"printings": rows})

    # ---- Decks ----
    @app.get("/api/decks")
    async def list_decks(ident: Identity = Depends(identity)) -> JSONResponse:
        return JSONResponse({"decks": await asyncio.to_thread(decks.list, cards, ident.user_id)})

    def _own_deck(deck_id: str, ident: Identity) -> Deck:
        deck = decks.get(deck_id)
        if deck is None or (deck.user_id or OWNER_ID) != ident.user_id:
            raise HTTPException(404, "deck not found")
        return deck

    @app.get("/api/decks/{deck_id}")
    async def get_deck(deck_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        deck = _own_deck(deck_id, ident)
        return JSONResponse({**deck.to_dict(), "validation": validate(deck, cards)})

    def _fill_printing_images(deck: Deck) -> None:
        """Cards pasted with "(SET) NUM" but no art yet: resolve images in bulk (best effort)."""
        missing = [
            (c.set_code, c.collector_number)
            for c in deck.mainboard
            if c.set_code and c.collector_number and not c.image
        ]
        if not missing:
            return
        try:
            images = resolve_printing_images(missing)
        except (OSError, ValueError) as exc:
            logger.warning("printing images unavailable: %s", exc)
            return
        for c in deck.mainboard:
            hit = images.get((c.set_code or "", c.collector_number or ""))
            if hit and not c.image:
                c.image, c.image_small = hit

    @app.post("/api/decks/parse")
    async def parse_deck_text(payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        """Bulk edit: parse a pasted list into {mainboard, commanders} without saving.
        Chosen printings survive a round trip ("1 Sol Ring (CMM) 391"), and new
        ones get their art resolved. Unknown names are reported, not dropped."""
        deck = parse_decklist(str(payload.get("text") or ""), name="edit")
        await asyncio.to_thread(canonicalize, deck, cards)
        await asyncio.to_thread(_fill_printing_images, deck)
        unknown = [dc.name for dc in deck.mainboard if cards.get(dc.name) is None] + [
            c for c in deck.commanders if cards.get(c) is None
        ]
        return JSONResponse(
            {"mainboard": [c.to_dict() for c in deck.mainboard], "commanders": deck.commanders, "unknown": unknown}
        )

    @app.post("/api/decks")
    async def save_deck(payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        if payload.get("deck_id"):
            _own_deck(str(payload["deck_id"]), ident)  # can't overwrite someone else's
        if "paste" in payload:
            deck = parse_decklist(payload["paste"], name=payload.get("name", "Imported deck"))
            if payload.get("deck_id"):
                deck.deck_id = str(payload["deck_id"])  # re-import updates in place
            await asyncio.to_thread(canonicalize, deck, cards)
            await asyncio.to_thread(_fill_printing_images, deck)
        else:
            deck = Deck(
                name=payload.get("name", "Untitled"),
                commanders=list(payload.get("commanders", [])),
                mainboard=[DeckCard.from_dict(c) for c in payload.get("mainboard", [])],
                deck_id=payload.get("deck_id") or Deck(name="x").deck_id,
            )
        deck.user_id = ident.user_id
        decks.save(deck)
        return JSONResponse({**deck.to_dict(), "validation": validate(deck, cards)})

    @app.delete("/api/decks/{deck_id}")
    async def delete_deck(deck_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        _own_deck(deck_id, ident)
        return JSONResponse({"deleted": decks.delete(deck_id)})

    # ---- Usage / budget ----
    @app.get("/api/usage")
    async def usage_summary() -> JSONResponse:
        return JSONResponse(await asyncio.to_thread(ledger().summary))

    def _check_budget(ident: Identity | None = None) -> None:
        if maintenance():
            raise HTTPException(503, "Full Pod is in maintenance mode — back soon")
        if not llm_enabled():
            return  # nothing can spend
        summary = ledger().summary()
        if summary["over_budget"]:
            log_event(logger, "budget.refused", logging.WARNING, scope="global", user=ident.user_id if ident else None)
            raise HTTPException(
                402,
                f"Daily budget reached (${summary['today_usd']:.2f} of ${summary['daily_budget_usd']:.2f}); "
                "running games finish, new games and generation wait until tomorrow.",
            )
        if ident is not None and not ident.is_owner:
            daily, monthly = user_budgets()
            mine = ledger().user_summary(ident.user_id)
            if daily is not None and mine["today_usd"] >= daily:
                log_event(logger, "budget.refused", logging.WARNING, scope="user_daily", user=ident.user_id)
                raise HTTPException(
                    402,
                    f"Your daily budget is used up (${mine['today_usd']:.2f} of ${daily:.2f}); free XMage-AI games still work.",
                )
            if monthly is not None and mine["month_usd"] >= monthly:
                log_event(logger, "budget.refused", logging.WARNING, scope="user_monthly", user=ident.user_id)
                raise HTTPException(
                    402,
                    f"Your monthly budget is used up (${mine['month_usd']:.2f} of ${monthly:.2f}); free XMage-AI games still work.",
                )

    # ---- Precons (bundled decks, playable by either seat) ----
    @app.get("/api/precons")
    async def list_precons() -> JSONResponse:
        return JSONResponse({"precons": await asyncio.to_thread(precons.list, cards.get)})

    # ---- AI decks (generated by bracket, persisted) ----
    def _api_key() -> str:
        key = anthropic_api_key()
        if not key:
            raise HTTPException(503, "LLM features are disabled on this server (no ANTHROPIC_API_KEY)")
        return key

    @app.get("/api/ai-decks")
    async def list_ai_decks() -> JSONResponse:
        return JSONResponse({"decks": ai_decks_store.list()})

    @app.get("/api/ai-decks/{deck_id}")
    async def get_ai_deck(deck_id: str) -> JSONResponse:
        record = ai_decks_store.get(deck_id)
        if record is None:
            raise HTTPException(404, "AI deck not found")
        return JSONResponse(record)

    @app.post("/api/ai-decks")
    async def create_ai_deck(payload: dict | None = None, ident: Identity = Depends(identity)) -> JSONResponse:
        """Generate one deck at the requested bracket (~45s: draft + gameplan)."""
        payload = payload or {}
        bracket = int(payload.get("bracket", 2))
        if bracket not in range(1, 6):
            raise HTTPException(400, "bracket must be 1-5")
        commander = payload.get("commander") or None
        if commander and cards.get(commander) is None:
            raise HTTPException(404, f"unknown commander: {commander}")
        _require_llm(ident)
        key = _api_key()
        _check_budget(ident)
        try:
            record = await asyncio.to_thread(
                generate_ai_deck, cards, bracket, api_key=key, commander=commander, store=ai_decks_store
            )
        except AssertionError as exc:
            raise HTTPException(422, f"generation failed: {exc}") from exc
        record["created_by"] = ident.user_id
        ai_decks_store.save(record)
        return JSONResponse(record)

    @app.delete("/api/ai-decks/{deck_id}")
    async def delete_ai_deck(deck_id: str) -> JSONResponse:
        return JSONResponse({"deleted": ai_decks_store.delete(deck_id)})

    # ---- Games ----
    @app.get("/api/games")
    async def recent_games(limit: int = 20, ident: Identity = Depends(identity)) -> JSONResponse:
        live = {gid for gid, g in registry.games.items() if g.task is None or not g.task.done()}
        owner = None if ident.is_owner else ident.user_id
        spend = spend_by_game(ledger().rows()) if llm_enabled() else {}
        return JSONResponse(
            {
                "games": await asyncio.to_thread(
                    list_games, registry.data_dir, max(1, min(limit, 100)), live, owner, spend, engine_pin()
                )
            }
        )

    def _history_visible(game_id: str, ident: Identity) -> dict:
        """A recorded game is visible to the owner, whoever created it, and
        everyone who sat at it (a table's guests need their paused game)."""
        s = summarize_game(registry.data_dir / game_id)
        if s is None:
            raise HTTPException(404, "unknown game")
        mine = (s.get("owner") or OWNER_ID) == ident.user_id or ident.user_id in (s.get("seat_people") or {}).values()
        if not ident.is_owner and not mine:
            raise HTTPException(404, "unknown game")
        return s

    def _load_events(game_id: str, since: int = 0) -> list[dict]:
        """A persisted stream from disk (events with seq >= since)."""
        path = registry.data_dir / game_id / "events.jsonl"
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):
                ev = json.loads(line)
                if int(ev.get("seq", 0)) >= since:
                    out.append(ev)
        return out

    @app.get("/api/games/{game_id}/events")
    async def game_events(game_id: str, since: int = 0, ident: Identity = Depends(identity)) -> JSONResponse:
        """The event stream of a game (for replays): live from memory, else from
        disk. `?since=<seq>` returns only events from that seq on (cheap resume)."""
        game = registry.get(game_id)
        if game is not None:
            if not _may_touch(game, ident):
                raise HTTPException(404, "unknown game")
            return JSONResponse({"events": [e.to_dict() for e in game.stream.snapshot(max(0, since))]})
        _history_visible(game_id, ident)
        return JSONResponse({"events": await asyncio.to_thread(_load_events, game_id, max(0, since))})

    @app.get("/api/games/{game_id}")
    async def game_info(game_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        """What a client needs before (or instead of) reading the stream: seats
        and labels, which seat is mine, status, turn, last seq, who it waits on."""
        game = registry.get(game_id)
        if game is not None:
            if not _may_touch(game, ident):
                raise HTTPException(404, "unknown game")
            events = game.stream.snapshot()
            created = next((e.data for e in events if e.type == "game.created"), {})
            decks = {e.seat: e.data.get("deck") for e in events if e.type == "seat.joined"}
            finished = next((e.data for e in reversed(events) if e.type == "game.finished"), None)
            labels = created.get("seat_labels") or {}
            turn = 0
            for e in reversed(events):
                if e.type == "engine.message":
                    m = TURN_RE.match(str(e.data.get("text", "")))
                    if m:
                        turn = int(m.group(1))
                        break
            return JSONResponse(
                {
                    "game_id": game_id,
                    "live": game.running,
                    "status": "running"
                    if game.running
                    else ("aborted" if (finished or {}).get("aborted") else "finished"),
                    "resume": resume_state(
                        {"finished": finished is not None, "aborted": bool((finished or {}).get("aborted"))},
                        game.running,
                        engine_pin(),
                    ),
                    "format": created.get("format"),
                    "seats": [
                        {"seat": s, "label": labels.get(s, s), "deck": decks.get(s), "human": s in game.human_seats}
                        for s in (created.get("players") or game.human_seats)
                    ],
                    "human_seats": list(game.human_seats),
                    "my_seat": _my_seat(game, ident),
                    "turn": turn,
                    "last_seq": events[-1].seq if events else -1,
                    "waiting_on": sorted(set(game.router._seats.values())),
                    "result": (finished or {}).get("result"),
                    "winner": (finished or {}).get("winner"),
                }
            )
        s = _history_visible(game_id, ident)
        events = await asyncio.to_thread(_load_events, game_id)
        created = next((e["data"] for e in events if e["type"] == "game.created"), {})
        people = created.get("seat_people") or {}
        humans = created.get("human_seats") or ["You"]
        mine = next((seat for seat, person in people.items() if person == ident.user_id), None)
        if mine is None and not people and (s.get("owner") or OWNER_ID) == ident.user_id:
            mine = "You"
        return JSONResponse(
            {
                "game_id": game_id,
                "live": False,
                "status": "aborted" if s["aborted"] else ("finished" if s["finished"] else "paused"),
                "resume": resume_state(s, False, engine_pin()),
                "format": s.get("format"),
                "seats": [{**seat, "human": seat["seat"] in humans} for seat in s["seats"]],
                "human_seats": humans,
                "my_seat": mine,
                "turn": s["turns"],
                "last_seq": events[-1]["seq"] if events else -1,
                "waiting_on": [],
                "result": s.get("result"),
                "winner": s.get("winner"),
            }
        )

    @app.post("/api/games/{game_id}/resume")
    async def resume_game(game_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        """Continue a paused game (docs/save-resume.md). Refused, with the
        reason, unless the resume model says resumable; the engine has to be
        idle (one RNG per JVM: a concurrent game would break the replay)."""
        if registry.get(game_id) is not None:
            raise HTTPException(409, "this game is already running — rejoin it")
        s = _history_visible(game_id, ident)
        state = resume_state(s, False, engine_pin())
        if not state["resumable"]:
            raise HTTPException(409, state["why"])
        if registry.running():
            raise HTTPException(
                409, "another game is running — resume needs the engine to itself; try again when it ends"
            )
        try:
            game = registry.resume(game_id)
        except Exception as exc:
            raise HTTPException(500, f"couldn't resume: {exc}") from exc
        return JSONResponse({"game_id": game_id, "replaying": game.resume_total})

    @app.delete("/api/games/{game_id}/history")
    async def delete_history(game_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        if registry.get(game_id) is not None:
            raise HTTPException(409, "game is still running — leave it first")
        _history_visible(game_id, ident)
        # A reported game's directory is the reproduction (the full stream,
        # the engine record); it stays until the report is closed.
        if game_id in await asyncio.to_thread(rp.open_report_games, registry.data_dir):
            raise HTTPException(409, "this game has an open problem report — its logs are kept until it is closed")
        return JSONResponse({"deleted": await asyncio.to_thread(delete_game_dir, registry.data_dir, game_id)})

    async def _resolve_ai_deck(spec: dict | None, *, rng: random.Random, cpu: bool) -> dict | None:
        """An AI seat's engine deck from its spec: a precon, a registry deck, a
        random registry deck of a bracket (generated when that bracket is empty),
        or None — a random precon, picked by the driver. Both game-creation paths
        (`POST /api/games` and a table start) go through here so a missing id or
        an empty bracket is an error on both, never a silent random precon."""
        spec = spec or {}
        deck: dict | None = None
        if spec.get("precon_id"):
            deck = precons.get(spec["precon_id"], cards.get)
            if deck is None:
                raise HTTPException(404, f"precon not found: {spec['precon_id']}")
        elif spec.get("ai_deck_id"):
            rec = ai_decks_store.get(spec["ai_deck_id"])
            if rec is None:
                raise HTTPException(404, f"AI deck not found: {spec['ai_deck_id']}")
            deck = as_engine_deck(rec)
        elif spec.get("bracket"):
            bracket = int(spec["bracket"])
            rec = ai_decks_store.random_for_bracket(bracket, rng)
            if rec is None:
                if not llm_enabled():
                    raise HTTPException(
                        503,
                        f"no generated deck at bracket {bracket} and generation is disabled (no ANTHROPIC_API_KEY)",
                    )
                rec = await asyncio.to_thread(
                    generate_ai_deck, cards, bracket, api_key=_api_key(), store=ai_decks_store
                )
            deck = as_engine_deck(rec)
        if cpu:
            # XMage's built-in AI pilots this seat: no LLM, no gameplan, no pilot process.
            deck = {**(deck or {}), "cpu": True}
        return deck

    @app.post("/api/games")
    async def create_game(config: dict | None = None, ident: Identity = Depends(identity)) -> JSONResponse:
        try:
            cfg = normalize_game_config(config)
        except AssertionError as exc:
            raise HTTPException(400, str(exc)) from exc
        await _await_engine()
        has_llm_seat = any(not o.get("cpu") for o in cfg["opponents"])
        if has_llm_seat:
            _require_llm(ident)
            _check_budget(ident)
        elif maintenance():
            raise HTTPException(503, "Full Pod is in maintenance mode — back soon")

        # Your seat: one of your decks, a bundled precon, or a random precon.
        deck_dck: str | None = None
        deck_name: str | None = None
        seat = cfg["seat"]
        if seat.get("deck_id"):
            deck = _own_deck(seat["deck_id"], ident)
            check = validate(deck, cards)
            # Names the index can't resolve at all (a typo, or a flavor name from
            # a deck saved before we knew them) reach XMage as a placeholder
            # printing it rejects mid-launch. Stop here, with the names.
            missing = check.get("unresolved") or []
            if missing:
                raise HTTPException(
                    422,
                    f"{len(missing)} card name(s) in this deck aren't cards we know: "
                    f"{', '.join(missing[:8])}{'…' if len(missing) > 8 else ''}. Check the spelling to play.",
                )
            bad = check.get("unsupported") or []
            if bad:
                raise HTTPException(
                    422,
                    f"The game engine doesn't have {len(bad)} card(s) in this deck yet: {', '.join(bad[:8])}{'…' if len(bad) > 8 else ''}. Swap them out to play.",
                )
            deck_dck = to_dck(deck, cards)
            deck_name = deck.name
        elif seat.get("precon_id"):
            precon = precons.get(seat["precon_id"], cards.get)
            if precon is None:
                raise HTTPException(404, "precon not found")
            deck_dck = "\n".join(precon["cards"]) + "\n"
            deck_name = precon["name"]

        rng = random.Random()
        ai_decks = [await _resolve_ai_deck(o, rng=rng, cpu=bool(o.get("cpu"))) for o in cfg["opponents"]]

        game = registry.create(
            human_deck_dck=deck_dck,
            human_deck_name=deck_name,
            ai_decks=ai_decks,
            player_name=cfg["player_name"] or (ident.name or None),
            owner=ident.user_id,
            host_person=_person(ident),
        )
        return JSONResponse({"game_id": game.game_id, "ai_decks": [(d or {}).get("name") for d in ai_decks]})

    def _person(ident: Identity) -> str:
        """Who is sitting at a table seat: the account."""
        return ident.user_id

    def _my_seat(game, ident: Identity) -> str | None:
        people = game.seat_people()
        me = _person(ident)
        for seat, person in people.items():
            if person and person == me:
                return seat
        if not any(people.values()) and game.owner in (None, ident.user_id):
            return "You"  # legacy games without seat people: the owner is the human
        return None

    def _may_touch(game, ident: Identity) -> bool:
        return ident.is_owner or game.owner in (None, ident.user_id) or _my_seat(game, ident) is not None

    @app.post("/api/games/{game_id}/pause")
    async def pause_game(game_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        """Pause = park (docs/save-resume.md): stop the processes, keep the
        record, come back with Resume. A game that can't be resumed is left
        (ended) instead; the response says which and why."""
        game = registry.get(game_id)
        if game is None or not _may_touch(game, ident):
            raise HTTPException(404, "unknown game")
        return JSONResponse({"game_id": game_id, **(await registry.pause(game_id))})

    @app.delete("/api/games/{game_id}")
    async def abort_game(game_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        """Leave = stop: kills the AI pilot and engine processes for this game."""
        game = registry.get(game_id)
        if game is None or not _may_touch(game, ident):
            raise HTTPException(404, "unknown game")
        await registry.abort(game_id)
        return JSONResponse({"aborted": game_id})

    # ---- Tables (pods): host, join by code, ready up, start ----
    def _table_or_404(code: str) -> dict:
        t = tables.by_code(code)
        if t is None:
            raise HTTPException(404, "no open table with that code")
        return t

    def _table_response(t: dict, ident: Identity) -> JSONResponse:
        return JSONResponse(public_view(t, _person(ident)))

    def _mutate(fn, *args):
        try:
            return fn(*args)
        except AssertionError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/tables")
    async def my_tables(ident: Identity = Depends(identity)) -> JSONResponse:
        me = _person(ident)
        return JSONResponse({"tables": [public_view(t, me) for t in tables.open_for(me)]})

    @app.post("/api/tables")
    async def create_table(payload: dict | None = None, ident: Identity = Depends(identity)) -> JSONResponse:
        payload = payload or {}
        name = str(payload.get("name") or ident.name or "Host")[:24]
        t = tables.create(_person(ident), name, int(payload.get("seats") or 2))
        return _table_response(t, ident)

    @app.get("/api/tables/{code}")
    async def get_table(code: str, ident: Identity = Depends(identity)) -> JSONResponse:
        return _table_response(_table_or_404(code), ident)

    @app.get("/api/tables/{code}/qr.svg")
    async def table_qr(code: str, request: Request, _: Identity = Depends(identity)) -> Response:
        """QR for the join link (SVG, generated locally — no external service).
        Points at FULLPOD_PUBLIC_URL when set, else the host this request came in
        on (the LAN address a phone can reach)."""
        t = _table_or_404(code)
        import qrcode
        import qrcode.image.svg

        link = f"{_public_url(request)}/#t/{t['code']}"
        img = qrcode.make(link, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
        return Response(content=img.to_string(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    @app.post("/api/tables/{code}/join")
    async def join_table(code: str, payload: dict | None = None, ident: Identity = Depends(identity)) -> JSONResponse:
        payload = payload or {}
        name = str(payload.get("name") or ident.name or "")[:24]
        return _table_response(_mutate(tables.join, _table_or_404(code), _person(ident), name), ident)

    @app.post("/api/tables/{code}/leave")
    async def leave_table(code: str, ident: Identity = Depends(identity)) -> JSONResponse:
        return _table_response(_mutate(tables.leave, _table_or_404(code), _person(ident)), ident)

    @app.post("/api/tables/{code}/seat")
    async def table_seat(code: str, payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        """Pick your deck: {deck: {kind: deck|precon|random, deck_id|precon_id}, name?}."""
        deck = payload.get("deck")
        if deck:
            deck = _resolve_seat_deck(dict(deck), ident)
        return _table_response(
            _mutate(tables.set_deck, _table_or_404(code), _person(ident), deck, payload.get("name")), ident
        )

    @app.post("/api/tables/{code}/ready")
    async def table_ready(code: str, payload: dict | None = None, ident: Identity = Depends(identity)) -> JSONResponse:
        ready = bool((payload or {}).get("ready", True))
        return _table_response(_mutate(tables.set_ready, _table_or_404(code), _person(ident), ready), ident)

    @app.post("/api/tables/{code}/ai")
    async def table_add_ai(code: str, payload: dict | None = None, ident: Identity = Depends(identity)) -> JSONResponse:
        payload = payload or {}
        cpu = bool(payload.get("cpu", not _llm_allowed(ident))) or not llm_enabled()
        if not cpu:
            _require_llm(ident)
        deck = payload.get("deck")
        if deck:
            deck = {
                "kind": deck.get("kind", "random"),
                "precon_id": deck.get("precon_id"),
                "ai_deck_id": deck.get("ai_deck_id"),
                "bracket": deck.get("bracket"),
                "label": deck.get("label") or "AI deck",
            }
        return _table_response(_mutate(tables.add_ai, _table_or_404(code), _person(ident), cpu, deck), ident)

    @app.delete("/api/tables/{code}/seats/{seat_id}")
    async def table_remove_seat(code: str, seat_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        return _table_response(_mutate(tables.remove_seat, _table_or_404(code), _person(ident), seat_id), ident)

    @app.post("/api/tables/{code}/size")
    async def table_resize(code: str, payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        return _table_response(
            _mutate(tables.resize, _table_or_404(code), _person(ident), int(payload.get("size") or 2)), ident
        )

    def _resolve_seat_deck(deck: dict, ident: Identity) -> dict:
        """A table seat's deck choice, validated for ownership; keeps a label for the join page."""
        kind = deck.get("kind") or ("deck" if deck.get("deck_id") else "precon" if deck.get("precon_id") else "random")
        if kind == "deck":
            d = _own_deck(str(deck["deck_id"]), ident)
            return {"kind": "deck", "deck_id": d.deck_id, "label": d.name}
        if kind == "precon":
            p = precons.get(str(deck["precon_id"]), cards.get)
            if p is None:
                raise HTTPException(404, "precon not found")
            return {"kind": "precon", "precon_id": deck["precon_id"], "label": p["name"]}
        return {"kind": "random", "label": "Random precon"}

    def _dck_for_human(deck: dict | None, rng: random.Random) -> tuple[str | None, str | None]:
        """(dck text, deck name) for a human seat; None = the driver picks a random precon."""
        if not deck or deck.get("kind") == "random":
            return None, None
        if deck.get("kind") == "deck":
            d = decks.get(deck["deck_id"])
            if d is None:
                raise HTTPException(404, "deck not found")
            return to_dck(d, cards), d.name
        p = precons.get(deck["precon_id"], cards.get)
        if p is None:
            raise HTTPException(404, "precon not found")
        return "\n".join(p["cards"]) + "\n", p["name"]

    @app.post("/api/tables/{code}/start")
    async def start_table(code: str, ident: Identity = Depends(identity)) -> JSONResponse:
        t = _table_or_404(code)
        if t["host"] != _person(ident):
            raise HTTPException(403, "only the host starts the game")
        why = tables.can_start(t)
        if why:
            raise HTTPException(409, why)
        humans = [s for s in t["seats"] if s["kind"] == "human"]
        ai_seats = [s for s in t["seats"] if s["kind"] != "human"]
        if any(s["kind"] == "ai" for s in ai_seats):
            _check_budget(ident)
        elif maintenance():
            raise HTTPException(503, "Full Pod is in maintenance mode — back soon")
        rng = random.Random()
        host_seat = next(s for s in humans if s["person"] == t["host"])
        host_dck, host_deck_name = _dck_for_human(host_seat.get("deck"), rng)
        guests = []
        for s in humans:
            if s is host_seat:
                continue
            dck, name = _dck_for_human(s.get("deck"), rng)
            if dck is None:
                # Random precon for a guest: pick now so the driver's own random
                # pick (host + AI seats) can't collide with it.
                p = precons.get(rng.choice(precons.ids()), cards.get)
                dck, name = "\n".join(p["cards"]) + "\n", p["name"]
            guests.append({"person": s["person"], "name": s["name"], "dck": dck, "deck_name": name})
        ai_decks = [
            await _resolve_ai_deck(s.get("deck"), rng=rng, cpu=s["kind"] == "cpu" or not llm_enabled())
            for s in ai_seats
        ]
        if not ai_decks and len(humans) < 2:
            raise HTTPException(409, "need at least two seats")
        await _await_engine()
        tables.mark_starting(t)
        try:
            game = registry.create(
                human_deck_dck=host_dck,
                human_deck_name=host_deck_name,
                ai_decks=ai_decks,
                player_name=host_seat["name"],
                owner=ident.user_id,
                host_person=t["host"],
                guests=guests,
            )
        except Exception:
            tables.reopen(t)
            raise
        tables.mark_playing(t, game.game_id)
        return JSONResponse({"game_id": game.game_id, **public_view(t, _person(ident))})

    @app.websocket("/ws/tables/{code}")
    async def table_socket(ws: WebSocket, code: str) -> None:
        """Live table view for the join page: pushes the public view on every change."""
        t = tables.by_code(code)
        ident = _identity_from_cookies(ws.cookies, ws.headers)
        if t is None or ident is None:
            await ws.close(code=4004, reason="unknown table")
            return
        await ws.accept()
        me = _person(ident)
        q = tables.hub.subscribe(t["table_id"])
        try:
            await ws.send_text(json.dumps({"type": "table", "table": public_view(t, me)}))
            while True:
                await q.get()  # wake-up only; the fresh table is re-read below
                full = tables.get(t["table_id"]) or t
                await ws.send_text(json.dumps({"type": "table", "table": public_view(full, me)}))
                if full.get("status") in ("playing", "done"):
                    break
        except WebSocketDisconnect:
            pass
        finally:
            tables.hub.unsubscribe(t["table_id"], q)

    @app.websocket("/ws/games/{game_id}")
    async def game_socket(ws: WebSocket, game_id: str, since: int = 0) -> None:
        # Accept before refusing: a close() before accept() is sent as an HTTP
        # 403 handshake rejection, which reaches the browser as a bare 1006 —
        # indistinguishable from a dropped network, so the client retried a
        # game the server no longer had, forever ("reconnecting…" after a
        # phone slept through a machine restart). After accept, the 4xxx
        # close codes below actually arrive.
        await ws.accept()
        game = registry.get(game_id)
        if game is None:
            await ws.close(code=4004, reason="unknown game")
            return
        ident = _identity_from_cookies(ws.cookies, ws.headers)
        if ident is None:
            await ws.close(code=4401, reason="sign in required")
            return
        if not _may_touch(game, ident):
            await ws.close(code=4403, reason="not your game")
            return
        my_seat = _my_seat(game, ident)
        human_seats: list[str] = list(game.human_seats)
        # Tell the client which seat it is (None = spectator); the client keys
        # its hand/decisions off this instead of assuming "You".
        await ws.send_text(json.dumps({"type": "seat", "seat": my_seat, "human_seats": human_seats}))
        if my_seat is not None:
            game.seat_connected(my_seat)

        def visible(event) -> dict | None:
            """Per-seat privacy: your own board (with your hand) and your own
            decisions; other humans' boards are dropped (spectators get the
            first human's board with hands stripped) and their decisions become
            a 'waiting for <seat>' marker."""
            d = event.to_dict()
            if event.seat is None or event.seat == my_seat or event.seat not in human_seats:
                return d
            if event.type == "board.state":
                # Another human's view: keep it (the table state is public) but
                # strip hands and the is_you flag; the client prefers its own
                # seat's boards and uses these only until one arrives.
                board = [{**p, "hand": [], "is_you": False} for p in (event.data.get("board") or [])]
                return {**d, "data": {**event.data, "board": board}}
            if event.type == "decision.requested":
                return {
                    **d,
                    "type": "decision.waiting",
                    "data": {
                        "seat": event.seat,
                        "kind": event.data.get("kind"),
                        "request_id": event.data.get("request_id"),
                    },
                }
            return d

        async def pump_events() -> None:
            async for event in game.stream.subscribe(since_seq=since):
                out = visible(event)
                if out is not None:
                    await ws.send_text(json.dumps({"type": "event", "event": out}))

        pump = asyncio.create_task(pump_events())
        try:
            while True:
                raw = await ws.receive_text()
                msg = json.loads(raw)
                if msg.get("type") == "decision":
                    ok = my_seat is not None and game.router.answer(
                        str(msg["request_id"]), str(msg["choice"]), seat=my_seat
                    )
                    if not ok:
                        await ws.send_text(
                            json.dumps({"type": "error", "message": "decision already answered, unknown, or not yours"})
                        )
                elif msg.get("type") == "ping":
                    await ws.send_text(json.dumps({"type": "pong"}))
                elif msg.get("type") == "undo":
                    # Undo = answer our pending decision with the rollback marker;
                    # the driver turns it into the engine's rollback request.
                    turns = max(0, min(3, int(msg.get("turns") or 0)))
                    pending = game.router.pending_for(my_seat) if my_seat else []
                    ok = bool(pending) and game.router.answer(pending[0], f"__undo__:{turns}", seat=my_seat)
                    if not ok:
                        await ws.send_text(
                            json.dumps(
                                {"type": "error", "message": "Undo needs a pending decision (wait for your priority)"}
                            )
                        )
                elif msg.get("type") == "stops":
                    applied = my_seat is not None and game.set_full_control(bool(msg.get("full_control")), seat=my_seat)
                    await ws.send_text(
                        json.dumps({"type": "stops", "full_control": bool(msg.get("full_control")), "applied": applied})
                    )
                else:
                    await ws.send_text(
                        json.dumps({"type": "error", "message": f"unknown message type: {msg.get('type')}"})
                    )
        except WebSocketDisconnect:
            pass
        finally:
            pump.cancel()
            with contextlib.suppress(BaseException):
                await pump
            if my_seat is not None:
                label = next(
                    (
                        e.data.get("seat_labels", {}).get(my_seat)
                        for e in game.stream.snapshot()
                        if e.type == "game.created"
                    ),
                    None,
                )
                game.seat_disconnected(my_seat, DISCONNECT_GRACE_S, label)

    if WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

    return app


app = create_app()
