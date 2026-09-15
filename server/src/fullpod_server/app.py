"""FastAPI app: cards, decks, game creation, event-stream websocket, web client."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
from contextlib import asynccontextmanager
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

from fullpod_server.auth import (
    ANON_COOKIE,
    OWNER_ID,
    SESSION_COOKIE,
    SESSION_DAYS,
    Allowlist,
    Identity,
    MagicLinks,
    PasteSender,
    UserStore,
    auth_enabled,
    maintenance,
    make_anon_cookie,
    make_cookie,
    read_anon_cookie,
    read_cookie,
    user_budgets,
)
from fullpod_server.card_data import CardIndex
from fullpod_server.deck_gen import AIDeckStore, as_engine_deck, generate_ai_deck
from fullpod_server.decks import (
    Deck,
    DeckCard,
    DeckStore,
    parse_decklist,
    to_dck,
    validate,
)
from fullpod_server.features import features, llm_enabled
from fullpod_server.game import GameRegistry
from fullpod_server.game_config import normalize_game_config
from fullpod_server.gameplan import import_legacy_plans
from fullpod_server.history import list_games
from fullpod_server.paths import under
from fullpod_server.precons import PreconStore
from fullpod_server.printings import PrintingsCache, resolve_printing_images
from fullpod_server.sweep import sweep_orphans
from fullpod_server.usage import ledger

logger = logging.getLogger(__name__)

DATA_DIR = under("FULLPOD_DATA_DIR", "games")
WEB_DIST = Path(__file__).resolve().parents[3] / "web" / "dist"
# Real XMage games by default; set FULLPOD_GAME_MODE=demo for the instant
# scripted UI-development game.
DEFAULT_MODE = os.environ.get("FULLPOD_GAME_MODE", "xmage")
# Start the shared XMage engine daemon on boot unless explicitly disabled
# (demo-only / test runs set FULLPOD_START_ENGINE=0).
START_ENGINE = os.environ.get("FULLPOD_START_ENGINE", "1") != "0"


def create_app() -> FastAPI:
    registry = GameRegistry(data_dir=DATA_DIR)
    cards = CardIndex()
    decks = DeckStore()
    ai_decks_store = AIDeckStore()
    precons = PreconStore()
    printings = PrintingsCache()
    users = UserStore()
    allowlist = Allowlist()
    links = MagicLinks()
    registry.cards = cards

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
        if START_ENGINE:
            from fullpod_server.xmage_launch import XMageServer

            await asyncio.to_thread(sweep_orphans)
            server = XMageServer(data_dir=under("FULLPOD_ENGINE_DIR", "engine"))
            await server.start()
            registry.xmage_server = server
            try:
                yield
            finally:
                await registry.shutdown_all()
                await server.stop()
        else:
            try:
                yield
            finally:
                await registry.shutdown_all()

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

    def _identity_from_cookies(cookies: dict) -> Identity | None:
        """None = not signed in (auth on). Auth off = the implicit owner."""
        client_id = read_anon_cookie(cookies.get(ANON_COOKIE)) or ""
        if auth_enabled():
            user_id = read_cookie(cookies.get(SESSION_COOKIE))
            user = users.get(user_id) if user_id else None
            if user is None:
                return None
            users.touch(user_id)
            return Identity(user_id=user["user_id"], name=user.get("name") or "", role=user.get("role", "friend"), email=user.get("email", ""), client_id=client_id)
        owner = users.get(OWNER_ID) or users.ensure_owner()
        return Identity(user_id=OWNER_ID, name=owner.get("name") or "", role="owner", email=owner.get("email", ""), client_id=client_id)

    def identity(request: Request) -> Identity:
        ident = _identity_from_cookies(request.cookies)
        if ident is None:
            raise HTTPException(401, "sign in required")
        return ident

    def owner_only(ident: Identity = Depends(identity)) -> Identity:
        if not ident.is_owner:
            raise HTTPException(403, "owner only")
        return ident

    @app.middleware("http")
    async def require_session(request: Request, call_next):
        path = request.url.path
        if auth_enabled() and path.startswith("/api/") and not path.startswith(PUBLIC_API) and _identity_from_cookies(request.cookies) is None:
            return JSONResponse({"detail": "sign in required"}, status_code=401)
        return await call_next(request)

    def _public_url(request: Request) -> str:
        return os.environ.get("FULLPOD_PUBLIC_URL") or f"{request.url.scheme}://{request.headers.get('host', request.url.netloc)}"

    def _set_cookie(resp: Response, name: str, value: str, request: Request, days: int) -> None:
        resp.set_cookie(name, value, max_age=days * 86400, httponly=True, samesite="lax", secure=request.url.scheme == "https", path="/")

    @app.get("/api/me")
    async def me(request: Request) -> Response:
        ident = _identity_from_cookies(request.cookies)
        if ident is None:
            raise HTTPException(401, "sign in required")
        daily, monthly = user_budgets()
        spend = await asyncio.to_thread(ledger().user_summary, ident.user_id) if llm_enabled() else {"today_usd": 0.0, "month_usd": 0.0}
        body = {
            "user_id": ident.user_id,
            "name": ident.name,
            "role": ident.role,
            "email": ident.email,
            "client_id": ident.client_id,
            "auth": auth_enabled(),
            "budget": None if ident.is_owner else {"daily_usd": daily, "monthly_usd": monthly, **spend},
        }
        resp = JSONResponse(body)
        if not ident.client_id:
            cid = make_anon_cookie()
            body["client_id"] = cid.split(".")[0]
            resp = JSONResponse(body)
            _set_cookie(resp, ANON_COOKIE, cid, request, 365)
        return resp

    @app.post("/api/me")
    async def rename_me(payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        user = users.rename(ident.user_id, str(payload.get("name") or ""))
        return JSONResponse({"name": (user or {}).get("name", "")})

    @app.post("/api/auth/request")
    async def auth_request(payload: dict, request: Request) -> JSONResponse:
        if not auth_enabled():
            return JSONResponse({"ok": True, "auth": False})
        ip = request.client.host if request.client else "?"
        return JSONResponse(await asyncio.to_thread(links.request, str(payload.get("email") or ""), ip, _public_url(request), allowlist))

    @app.get("/auth/verify")
    async def auth_verify(token: str, request: Request) -> Response:
        email = links.verify(token) if auth_enabled() else None
        if not email:
            return RedirectResponse("/#login?error=expired", status_code=302)
        user = users.upsert_by_email(email)
        resp = RedirectResponse("/", status_code=302)
        _set_cookie(resp, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
        return resp

    @app.post("/api/auth/logout")
    async def auth_logout() -> Response:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    # ---- Owner admin ----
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

    @app.get("/api/admin/pending-links")
    async def admin_pending(_: Identity = Depends(owner_only)) -> JSONResponse:
        sender = links.sender
        return JSONResponse({"links": sender.pending() if isinstance(sender, PasteSender) else [], "sender": sender.kind})

    @app.get("/api/admin/users")
    async def admin_users(_: Identity = Depends(owner_only)) -> JSONResponse:
        spend = (await asyncio.to_thread(ledger().summary))["by_user"] if llm_enabled() else {}
        rows = [{**u, "total_usd": spend.get(u["user_id"], 0.0), **ledger().user_summary(u["user_id"])} for u in users.list()]
        return JSONResponse({"users": rows})

    @app.get("/api/admin/requests")
    async def admin_requests(_: Identity = Depends(owner_only)) -> JSONResponse:
        return JSONResponse({"requests": links.store.rows("access_requests")[-200:]})

    # ---- Status / health ----
    def _status() -> dict:
        server = registry.xmage_server
        if not START_ENGINE:
            engine = "off"
        elif server is None or not getattr(server, "running", False):
            engine = "down"
        else:
            pool = getattr(server, "pool", None)
            engine = "ready" if pool is None or pool.ready else "warming"
        running = sum(1 for g in registry.games.values() if g.task is None or not g.task.done())
        return {
            "features": {**features(), "auth": auth_enabled(), "maintenance": maintenance()},
            "engine": engine,
            "games_running": running,
            "mode": DEFAULT_MODE,
        }

    @app.get("/api/status")
    async def status() -> JSONResponse:
        return JSONResponse(_status())

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        s = _status()
        return JSONResponse(s, status_code=200 if s["engine"] in ("ready", "off") else 503)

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
        missing = [(c.set_code, c.collector_number) for c in deck.mainboard if c.set_code and c.collector_number and not c.image]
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

    @app.post("/api/decks")
    async def save_deck(payload: dict, ident: Identity = Depends(identity)) -> JSONResponse:
        if payload.get("deck_id"):
            _own_deck(str(payload["deck_id"]), ident)  # can't overwrite someone else's
        if "paste" in payload:
            deck = parse_decklist(payload["paste"], name=payload.get("name", "Imported deck"))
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
            raise HTTPException(
                402,
                f"Daily budget reached (${summary['today_usd']:.2f} of ${summary['daily_budget_usd']:.2f}); "
                "running games finish, new games and generation wait until tomorrow.",
            )
        if ident is not None and not ident.is_owner:
            daily, monthly = user_budgets()
            mine = ledger().user_summary(ident.user_id)
            if daily is not None and mine["today_usd"] >= daily:
                raise HTTPException(402, f"Your daily budget is used up (${mine['today_usd']:.2f} of ${daily:.2f}); free XMage-AI games still work.")
            if monthly is not None and mine["month_usd"] >= monthly:
                raise HTTPException(402, f"Your monthly budget is used up (${mine['month_usd']:.2f} of ${monthly:.2f}); free XMage-AI games still work.")

    # ---- Precons (bundled decks, playable by either seat) ----
    @app.get("/api/precons")
    async def list_precons() -> JSONResponse:
        return JSONResponse({"precons": await asyncio.to_thread(precons.list, cards.get)})

    # ---- AI decks (generated by bracket, persisted) ----
    def _api_key() -> str:
        from fullpod_server.xmage_launch import _mage_env

        key = _mage_env().get("ANTHROPIC_API_KEY", "")
        if not key:
            raise HTTPException(503, "ANTHROPIC_API_KEY not configured (spike/mage-bench/.env)")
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
        if not llm_enabled():
            raise HTTPException(503, "LLM opponents are disabled on this server (FULLPOD_LLM=off); deck generation needs them")
        key = _api_key()
        _check_budget(ident)
        try:
            record = await asyncio.to_thread(generate_ai_deck, cards, bracket, api_key=key, commander=commander, store=ai_decks_store)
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
        return JSONResponse({"games": await asyncio.to_thread(list_games, registry.data_dir, max(1, min(limit, 100)), live, owner)})

    @app.post("/api/games")
    async def create_game(config: dict | None = None, ident: Identity = Depends(identity)) -> JSONResponse:
        try:
            cfg = normalize_game_config(config)
        except AssertionError as exc:
            raise HTTPException(400, str(exc)) from exc
        mode = cfg["mode"] or DEFAULT_MODE
        has_llm_seat = any(not o.get("cpu") for o in cfg["opponents"])
        if mode == "xmage" and has_llm_seat:
            _check_budget(ident)
        elif maintenance():
            raise HTTPException(503, "Full Pod is in maintenance mode — back soon")

        # Your seat: one of your decks, a bundled precon, or a random precon.
        deck_dck: str | None = None
        deck_name: str | None = None
        seat = cfg["seat"]
        if seat.get("deck_id"):
            deck = _own_deck(seat["deck_id"], ident)
            deck_dck = to_dck(deck, cards)
            deck_name = deck.name
        elif seat.get("precon_id"):
            precon = precons.get(seat["precon_id"], cards.get)
            if precon is None:
                raise HTTPException(404, "precon not found")
            deck_dck = "\n".join(precon["cards"]) + "\n"
            deck_name = precon["name"]

        # Opponents: a precon, a registry deck, a random registry deck of a
        # bracket (generated if that bracket is empty), or a random precon (None).
        ai_decks: list[dict | None] = []
        for o in cfg["opponents"]:
            deck: dict | None
            if o.get("precon_id"):
                deck = precons.get(o["precon_id"], cards.get)
                if deck is None:
                    raise HTTPException(404, f"precon not found: {o['precon_id']}")
            elif o.get("ai_deck_id"):
                rec = ai_decks_store.get(o["ai_deck_id"])
                if rec is None:
                    raise HTTPException(404, f"AI deck not found: {o['ai_deck_id']}")
                deck = as_engine_deck(rec)
            elif o.get("bracket"):
                rec = ai_decks_store.random_for_bracket(o["bracket"], random.Random())
                if rec is None:
                    if not llm_enabled():
                        raise HTTPException(503, f"no generated deck at bracket {o['bracket']} and generation is disabled (FULLPOD_LLM=off)")
                    rec = await asyncio.to_thread(generate_ai_deck, cards, o["bracket"], api_key=_api_key(), store=ai_decks_store)
                deck = as_engine_deck(rec)
            else:
                deck = None
            if o.get("cpu"):
                # XMage's built-in AI pilots this seat: no LLM, no gameplan, no pilot process.
                deck = {**(deck or {}), "cpu": True}
            ai_decks.append(deck)

        game = registry.create(
            mode=mode,
            human_deck_dck=deck_dck,
            human_deck_name=deck_name,
            ai_decks=ai_decks,
            player_name=cfg["player_name"] or (ident.name or None),
            owner=ident.user_id,
        )
        return JSONResponse(
            {"game_id": game.game_id, "mode": mode, "ai_decks": [(d or {}).get("name") for d in ai_decks]}
        )

    def _may_touch(game, ident: Identity) -> bool:
        return ident.is_owner or game.owner in (None, ident.user_id)

    @app.delete("/api/games/{game_id}")
    async def abort_game(game_id: str, ident: Identity = Depends(identity)) -> JSONResponse:
        """Leave = stop: kills the AI pilot and engine processes for this game."""
        game = registry.get(game_id)
        if game is None or not _may_touch(game, ident):
            raise HTTPException(404, "unknown game")
        await registry.abort(game_id)
        return JSONResponse({"aborted": game_id})

    @app.websocket("/ws/games/{game_id}")
    async def game_socket(ws: WebSocket, game_id: str, since: int = 0) -> None:
        game = registry.get(game_id)
        if game is None:
            await ws.close(code=4004, reason="unknown game")
            return
        ident = _identity_from_cookies(ws.cookies)
        if ident is None:
            await ws.close(code=4401, reason="sign in required")
            return
        if not _may_touch(game, ident):
            await ws.close(code=4403, reason="not your game")
            return
        await ws.accept()

        async def pump_events() -> None:
            async for event in game.stream.subscribe(since_seq=since):
                await ws.send_text(json.dumps({"type": "event", "event": event.to_dict()}))

        pump = asyncio.create_task(pump_events())
        try:
            while True:
                raw = await ws.receive_text()
                msg = json.loads(raw)
                if msg.get("type") == "decision":
                    ok = game.router.answer(str(msg["request_id"]), str(msg["choice"]))
                    if not ok:
                        await ws.send_text(
                            json.dumps({"type": "error", "message": "decision already answered or unknown"})
                        )
                elif msg.get("type") == "stops":
                    applied = game.set_full_control(bool(msg.get("full_control")))
                    await ws.send_text(json.dumps({"type": "stops", "full_control": bool(msg.get("full_control")), "applied": applied}))
                else:
                    await ws.send_text(json.dumps({"type": "error", "message": f"unknown message type: {msg.get('type')}"}))
        except WebSocketDisconnect:
            pass
        finally:
            pump.cancel()
            with contextlib.suppress(BaseException):
                await pump

    if WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

    return app


app = create_app()
