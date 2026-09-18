"""Card lookups, printings, precons and the usage summary — read-only and not
per-user. Signed-in (the middleware), except the exact-name lookup
(`/cards/by-name/`), which a signed-out shared replay also needs for images
and oracle text (`app.py` PUBLIC_API, `routes/share.py`)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from fullpod_server import shapes as S
from fullpod_server.deps import Svc
from fullpod_server.usage import ledger

router = APIRouter(prefix="/api")


@router.get("/cards/search")
async def search_cards(q: str, svc: Svc, limit: int = 30) -> S.CardSearch:
    return {"cards": await asyncio.to_thread(svc.cards.search, q, min(limit, 100))}


@router.get("/cards/by-name/{name:path}")
async def card_by_name(name: str, svc: Svc) -> S.Card:
    card = await asyncio.to_thread(svc.cards.get, name)
    if card is None:
        raise HTTPException(404, f"card not found: {name}")
    return card


@router.get("/cards/{oracle_id}/printings")
async def card_printings(oracle_id: str, svc: Svc) -> S.Printings:
    try:
        rows = await asyncio.to_thread(svc.printings.get, oracle_id)
    except AssertionError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(502, f"Scryfall unavailable: {exc}") from exc
    return {"printings": rows}


@router.get("/precons")
async def list_precons(svc: Svc) -> S.Precons:
    """Bundled decks, playable by either seat."""
    return {"precons": await asyncio.to_thread(svc.precons.list, svc.cards.get)}


@router.get("/usage")
async def usage_summary() -> S.UsageSummary:
    return await asyncio.to_thread(ledger().summary)
