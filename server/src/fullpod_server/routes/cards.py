"""Card lookups, printings, precons and the usage summary — read-only,
signed-in (the middleware) but not per-user."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from fullpod_server.deps import Svc
from fullpod_server.usage import ledger

router = APIRouter(prefix="/api")


@router.get("/cards/search")
async def search_cards(q: str, svc: Svc, limit: int = 30) -> JSONResponse:
    results = await asyncio.to_thread(svc.cards.search, q, min(limit, 100))
    return JSONResponse({"cards": results})


@router.get("/cards/by-name/{name:path}")
async def card_by_name(name: str, svc: Svc) -> JSONResponse:
    card = await asyncio.to_thread(svc.cards.get, name)
    if card is None:
        raise HTTPException(404, f"card not found: {name}")
    return JSONResponse(card)


@router.get("/cards/{oracle_id}/printings")
async def card_printings(oracle_id: str, svc: Svc) -> JSONResponse:
    try:
        rows = await asyncio.to_thread(svc.printings.get, oracle_id)
    except AssertionError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(502, f"Scryfall unavailable: {exc}") from exc
    return JSONResponse({"printings": rows})


@router.get("/precons")
async def list_precons(svc: Svc) -> JSONResponse:
    """Bundled decks, playable by either seat."""
    return JSONResponse({"precons": await asyncio.to_thread(svc.precons.list, svc.cards.get)})


@router.get("/usage")
async def usage_summary() -> JSONResponse:
    return JSONResponse(await asyncio.to_thread(ledger().summary))
