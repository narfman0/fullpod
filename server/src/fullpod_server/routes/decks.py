"""Your decks (docs/decks.md) and the generated AI decks (docs/ai-opponents.md)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from fullpod_server import shapes as S
from fullpod_server.auth import OWNER_ID, Identity
from fullpod_server.card_data import CardIndex
from fullpod_server.deck_gen import generate_ai_deck
from fullpod_server.decks import Deck, DeckCard, canonicalize, parse_decklist, validate
from fullpod_server.deps import Ident, Svc, check_budget, require_llm
from fullpod_server.models import AIDeckCreate, DeckParse, DeckSave, TokenArtSet
from fullpod_server.services import Services

router = APIRouter(prefix="/api")


def own_deck(svc: Services, deck_id: str, ident: Identity) -> S.Deck:
    deck = svc.decks.get(deck_id)
    if deck is None or (deck.user_id or OWNER_ID) != ident.user_id:
        raise HTTPException(404, "deck not found")
    return deck


def _fill_printing_images(deck: Deck, cards: CardIndex) -> None:
    """Cards pasted with "(SET) NUM" but no art yet: their images from the
    index's printings, in one query. A printing the index doesn't carry (a
    non-English or digital-only one pasted from Moxfield) keeps the card's
    default art."""
    lines = [*deck.mainboard, *deck.commanders]
    missing = [(c.set_code, c.collector_number) for c in lines if c.set_code and c.collector_number and not c.image]
    if not missing:
        return
    images = cards.printing_images(missing)
    for c in lines:
        hit = images.get(((c.set_code or "").upper(), c.collector_number or ""))
        if hit and not c.image:
            c.image, c.image_small = hit


@router.get("/decks")
async def list_decks(ident: Ident, svc: Svc) -> S.Decks:
    return {"decks": await asyncio.to_thread(svc.decks.list, svc.cards, ident.user_id)}


@router.get("/decks/{deck_id}")
async def get_deck(deck_id: str, ident: Ident, svc: Svc) -> S.Deck:
    deck = own_deck(svc, deck_id, ident)
    return {**deck.to_dict(), "validation": validate(deck, svc.cards)}


@router.post("/decks/parse")
async def parse_deck_text(body: DeckParse, ident: Ident, svc: Svc) -> S.ParsedDeck:
    """Bulk edit: parse a pasted list into {mainboard, commanders} without saving.
    Chosen printings survive a round trip ("1 Sol Ring (CMM) 391"), and new
    ones get their art resolved. Unknown names are reported, not dropped."""
    deck = parse_decklist(body.text, name="edit")
    await asyncio.to_thread(canonicalize, deck, svc.cards)
    await asyncio.to_thread(_fill_printing_images, deck, svc.cards)
    unknown = [dc.name for dc in [*deck.mainboard, *deck.commanders] if svc.cards.get(dc.name) is None]
    return {
        "mainboard": [c.to_dict() for c in deck.mainboard],
        "commanders": [c.to_dict() for c in deck.commanders],
        "unknown": unknown,
    }


@router.post("/decks")
async def save_deck(body: DeckSave, ident: Ident, svc: Svc) -> S.Deck:
    """Three shapes: `{paste, name?, deck_id?}` imports a list; `{precon_id,
    name?}` clones a bundled precon into your decks; otherwise a structured
    `{name, commanders, mainboard, deck_id?}` from the builder."""
    if body.deck_id:
        own_deck(svc, body.deck_id, ident)  # can't overwrite someone else's
    if body.paste is not None:
        deck = parse_decklist(body.paste, name=body.name or "Imported deck")
        if body.deck_id:
            deck.deck_id = body.deck_id  # re-import updates in place
        await asyncio.to_thread(canonicalize, deck, svc.cards)
        await asyncio.to_thread(_fill_printing_images, deck, svc.cards)
    elif body.precon_id:
        # Clone: the precon's list as your own deck, to adapt (docs/decks.md).
        precon = svc.precons.get(body.precon_id, svc.cards.get)
        if precon is None:
            raise HTTPException(404, "precon not found")
        deck = parse_decklist("\n".join(precon["cards"]), name=body.name or precon["name"])
        await asyncio.to_thread(canonicalize, deck, svc.cards)
        await asyncio.to_thread(_fill_printing_images, deck, svc.cards)
    else:
        deck = Deck(
            name=body.name or "Untitled",
            commanders=[DeckCard.from_dict(c if isinstance(c, str) else c.model_dump()) for c in body.commanders],
            mainboard=[DeckCard.from_dict(c.model_dump()) for c in body.mainboard],
            deck_id=body.deck_id or Deck(name="x").deck_id,
        )
    deck.user_id = ident.user_id
    svc.decks.save(deck)
    return {**deck.to_dict(), "validation": validate(deck, svc.cards)}


@router.delete("/decks/{deck_id}")
async def delete_deck(deck_id: str, ident: Ident, svc: Svc) -> S.Deleted:
    own_deck(svc, deck_id, ident)
    return {"deleted": svc.decks.delete(deck_id)}


@router.post("/decks/{deck_id}/token-art")
async def set_deck_token_art(deck_id: str, body: TokenArtSet, ident: Ident, svc: Svc) -> S.TokenArtOverrides:
    """This deck's pick for a token it makes — wins over the player's own
    default (`POST /api/me/token-art`, `docs/decks.md "Token art"`)."""
    own_deck(svc, deck_id, ident)
    choice = body.choice.model_dump() if body.choice else None
    deck = await asyncio.to_thread(svc.decks.set_token_art, deck_id, body.signature, choice)
    return {"token_art": (deck or Deck(name="")).token_art}


# ---- AI decks (generated by bracket, persisted) ----


@router.get("/ai-decks")
async def list_ai_decks(svc: Svc) -> S.AIDecks:
    return {"decks": svc.ai_decks.list()}


@router.get("/ai-decks/{deck_id}")
async def get_ai_deck(deck_id: str, svc: Svc) -> S.AIDeckRecord:
    record = svc.ai_decks.get(deck_id)
    if record is None:
        raise HTTPException(404, "AI deck not found")
    return record


@router.post("/ai-decks")
async def create_ai_deck(ident: Ident, svc: Svc, body: AIDeckCreate | None = None) -> S.AIDeckRecord:
    """Generate one deck at the requested bracket (~45s: draft + gameplan)."""
    body = body or AIDeckCreate()
    if body.bracket not in range(1, 6):
        raise HTTPException(400, "bracket must be 1-5")
    commander = body.commander or None
    if commander and svc.cards.get(commander) is None:
        raise HTTPException(404, f"unknown commander: {commander}")
    require_llm(ident)
    check_budget(svc, ident)
    try:
        record = await asyncio.to_thread(
            generate_ai_deck, svc.cards, body.bracket, commander=commander, store=svc.ai_decks
        )
    except AssertionError as exc:
        raise HTTPException(422, f"generation failed: {exc}") from exc
    record["created_by"] = ident.user_id
    svc.ai_decks.save(record)
    return record


@router.delete("/ai-decks/{deck_id}")
async def delete_ai_deck(deck_id: str, svc: Svc) -> S.Deleted:
    return {"deleted": svc.ai_decks.delete(deck_id)}
