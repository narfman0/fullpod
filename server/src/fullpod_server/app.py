"""FastAPI app: cards, decks, game creation, event-stream websocket, web client."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from fullpod_server.card_data import CardIndex
from fullpod_server.decks import (
    Deck,
    DeckCard,
    DeckStore,
    parse_decklist,
    to_dck,
    validate,
)
from fullpod_server.game import GameRegistry

logger = logging.getLogger(__name__)

DATA_DIR = Path(os.environ.get("FULLPOD_DATA_DIR", str(Path.home() / ".fullpod" / "games")))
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
    registry.cards = cards

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Build the card index and import the user's decks (both cheap/idempotent).
        await asyncio.to_thread(cards.build)
        with contextlib.suppress(Exception):
            imported = await asyncio.to_thread(decks.import_user_mtg_decks)
            if imported:
                logger.info("Imported %d decks from ~/workspace/mtg/decks", imported)
        if START_ENGINE:
            from fullpod_server.xmage_launch import XMageServer

            server = XMageServer(data_dir=DATA_DIR.parent / "engine")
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

    app = FastAPI(title="Full Pod", lifespan=lifespan)
    app.state.registry = registry
    app.state.cards = cards
    app.state.decks = decks

    # ---- Cards ----
    @app.get("/api/cards/search")
    async def search_cards(q: str, limit: int = 30) -> JSONResponse:
        results = await asyncio.to_thread(cards.search, q, min(limit, 100))
        return JSONResponse({"cards": results})

    @app.get("/api/cards/by-name/{name}")
    async def card_by_name(name: str) -> JSONResponse:
        card = await asyncio.to_thread(cards.get, name)
        if card is None:
            raise HTTPException(404, f"card not found: {name}")
        return JSONResponse(card)

    # ---- Decks ----
    @app.get("/api/decks")
    async def list_decks() -> JSONResponse:
        return JSONResponse({"decks": decks.list()})

    @app.get("/api/decks/{deck_id}")
    async def get_deck(deck_id: str) -> JSONResponse:
        deck = decks.get(deck_id)
        if deck is None:
            raise HTTPException(404, "deck not found")
        return JSONResponse({**deck.to_dict(), "validation": validate(deck, cards)})

    @app.post("/api/decks")
    async def save_deck(payload: dict) -> JSONResponse:
        if "paste" in payload:
            deck = parse_decklist(payload["paste"], name=payload.get("name", "Imported deck"))
        else:
            deck = Deck(
                name=payload.get("name", "Untitled"),
                commanders=list(payload.get("commanders", [])),
                mainboard=[DeckCard(c["name"], int(c["count"])) for c in payload.get("mainboard", [])],
                deck_id=payload.get("deck_id") or Deck(name="x").deck_id,
            )
        decks.save(deck)
        return JSONResponse({**deck.to_dict(), "validation": validate(deck, cards)})

    @app.delete("/api/decks/{deck_id}")
    async def delete_deck(deck_id: str) -> JSONResponse:
        return JSONResponse({"deleted": decks.delete(deck_id)})

    # ---- Games ----
    @app.post("/api/games")
    async def create_game(config: dict | None = None) -> JSONResponse:
        config = config or {}
        mode = config.get("mode", DEFAULT_MODE)
        deck_id = config.get("deck_id")
        deck_dck: str | None = None
        deck_name: str | None = None
        if deck_id:
            deck = decks.get(deck_id)
            if deck is None:
                raise HTTPException(404, "deck not found")
            deck_dck = to_dck(deck, cards)
            deck_name = deck.name
        game = registry.create(mode=mode, human_deck_dck=deck_dck, human_deck_name=deck_name)
        return JSONResponse({"game_id": game.game_id, "mode": mode})

    @app.delete("/api/games/{game_id}")
    async def abort_game(game_id: str) -> JSONResponse:
        """Leave = stop: kills the AI pilot and engine processes for this game."""
        if not await registry.abort(game_id):
            raise HTTPException(404, "unknown game")
        return JSONResponse({"aborted": game_id})

    @app.websocket("/ws/games/{game_id}")
    async def game_socket(ws: WebSocket, game_id: str, since: int = 0) -> None:
        game = registry.get(game_id)
        if game is None:
            await ws.close(code=4004, reason="unknown game")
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
