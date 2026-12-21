"""Card lookups, printings, precons and the usage summary — read-only and not
per-user. Signed-in (the middleware), except the exact-name lookup
(`/cards/by-name/`), which a signed-out shared replay also needs for images
and oracle text (`app.py` PUBLIC_API, `routes/share.py`), and the usage
summary, which is the owner's."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from fullpod_server import shapes as S
from fullpod_server.deps import Owner, Svc
from fullpod_server.models import TokenArtSet
from fullpod_server.services import Services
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
    """Every English paper printing, the card's default art first (`card_data.
    printing_order`); out of the index, no Scryfall call. Empty for an id it
    doesn't know."""
    return {"printings": await asyncio.to_thread(svc.cards.printings, oracle_id)}


@router.get("/tokens/art")
async def token_art(name: str, svc: Svc, power: str = "", toughness: str = "") -> S.TokenArt:
    """A token's art by signature (name + power/toughness): the system
    default (oldest Scryfall print) plus every print, for the override
    picker. No card-not-found 404 — an unmatched token (XMage has some
    Scryfall doesn't carry the same way) just gets an empty result, same as
    the text-only fallback it already renders as (`docs/decks.md "Token art"`)."""
    from fullpod_server.token_art import signature as sig

    prints = await asyncio.to_thread(svc.token_art.prints, name, power or None, toughness or None)
    return {
        "signature": sig(name, power or None, toughness or None),
        "default": prints[0] if prints else None,
        "prints": prints,
    }


async def stored_token_art(svc: Services, body: TokenArtSet) -> dict | None:
    """What a token-art pick stores (#122), for the player- and deck-level
    routes: the print the picker offered for that signature
    (`TokenArtIndex.choice`), not the request's own fields; None clears.
    A pick that is no print of that token is a 422."""
    if body.choice is None:
        return None
    choice = await asyncio.to_thread(
        svc.token_art.choice, body.signature, body.choice.set, body.choice.collector_number
    )
    if choice is None:
        raise HTTPException(422, "not a print of this token")
    return choice


@router.get("/precons")
async def list_precons(svc: Svc) -> S.Precons:
    """Bundled decks, playable by either seat."""
    return {"precons": await asyncio.to_thread(svc.precons.list, svc.cards.get)}


@router.get("/usage")
async def usage_summary(_: Owner) -> S.UsageSummary:
    """The box's LLM ledger — everyone's spend, the providers, the credit
    liability, the daily budget — is the owner's alone; an account's own
    spend and balance are `/api/me/credits`."""
    return await asyncio.to_thread(ledger().summary)
