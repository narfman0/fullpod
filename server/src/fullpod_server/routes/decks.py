"""Your decks (docs/decks.md), the generated AI decks (docs/ai-opponents.md),
and the strengthen pass over one of your own (docs/deck-strengthen.md)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from fullpod_server import moxfield
from fullpod_server import shapes as S
from fullpod_server.auth import OWNER_ID, Identity
from fullpod_server.brackets import estimate_bracket
from fullpod_server.card_data import CardIndex
from fullpod_server.deck_gen import generate_ai_deck
from fullpod_server.decks import Deck, DeckCard, canonicalize, parse_decklist, validate
from fullpod_server.deps import Ident, Owner, Svc, check_budget, require_llm
from fullpod_server.models import AIDeckCreate, DeckParse, DeckSave, MoxfieldLink, StrengthenRequest, TokenArtSet
from fullpod_server.services import Services
from fullpod_server.strengthen import (
    Busy,
    cached_strengthen,
    clean_goal,
    entries_of,
    latest_for,
    only_one,
    request_hash,
    strengthen_deck,
)

router = APIRouter(prefix="/api")


def own_deck(svc: Services, deck_id: str, ident: Identity) -> Deck:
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


async def moxfield_deck(svc: Services, public_id: str, ident: Identity, name: str | None = None) -> Deck:
    """One public Moxfield deck as a Deck, ready to save: their list rendered
    as the paste `parse_decklist` reads, then the same canonicalize/art pass
    any import gets (`docs/decks.md` "Moxfield sync"). Rate-limited per
    account; a Moxfield that won't answer is an `HTTPException`, so the
    caller never saves half a list."""
    try:
        moxfield.check_rate(ident.user_id)
        data = await moxfield.fetch_deck(public_id)
        title, paste = moxfield.deck_paste(data)
    except moxfield.MoxfieldError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    deck = parse_decklist(paste, name=name or title)
    await asyncio.to_thread(canonicalize, deck, svc.cards)
    await asyncio.to_thread(_fill_printing_images, deck, svc.cards)
    deck.source = {"moxfield": public_id}
    return deck


def precon_deck(svc: Services, precon_id: str, name: str | None = None) -> tuple[dict, Deck]:
    """A bundled precon parsed into a Deck. One parse for both readers — the
    clone (`POST /api/decks {precon_id}`) and the read-only view
    (`GET /api/precons/{id}`) — so what you look at is what you get."""
    precon = svc.precons.get(precon_id, svc.cards.get)
    if precon is None:
        raise HTTPException(404, "precon not found")
    deck = parse_decklist("\n".join(precon["cards"]), name=name or precon["name"])
    canonicalize(deck, svc.cards)
    _fill_printing_images(deck, svc.cards)
    return precon, deck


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
    """Four shapes: `{paste, name?, deck_id?}` imports a list; `{precon_id,
    name?}` clones a bundled precon and `{ai_deck_id, name?}` a generated deck
    into your decks; otherwise a structured `{name, commanders, mainboard,
    deck_id?}` from the builder."""
    # The stored deck, when this save targets one: you can't overwrite someone
    # else's, and what these shapes don't carry is kept below.
    before = own_deck(svc, body.deck_id, ident) if body.deck_id else None
    if body.paste is not None:
        # A paste that is just a Moxfield deck link is fetched instead of
        # parsed, and the deck keeps the link so Sync can re-read it.
        mox = moxfield.public_id(body.paste)
        if mox:
            deck = await moxfield_deck(svc, mox, ident, body.name)
        else:
            deck = parse_decklist(body.paste, name=body.name or "Imported deck")
            await asyncio.to_thread(canonicalize, deck, svc.cards)
            await asyncio.to_thread(_fill_printing_images, deck, svc.cards)
        if body.deck_id:
            deck.deck_id = body.deck_id  # re-import updates in place
    elif body.precon_id:
        # Clone: the precon's list as your own deck, to adapt (docs/decks.md).
        _, deck = await asyncio.to_thread(precon_deck, svc, body.precon_id, body.name)
    elif body.ai_deck_id:
        # The same for a generated deck: its own lines, the commander apart
        # (`deck_gen.entries_to_deck`), so the view's Clone works on both.
        record = svc.ai_deck(body.ai_deck_id)
        if record is None:
            raise HTTPException(404, "AI deck not found")
        deck = Deck(
            name=body.name or record["name"],
            commanders=[DeckCard(record["commander"], 1)],
            mainboard=[DeckCard.from_dict(c) for c in record["cards"] if c["name"] != record["commander"]],
        )
        await asyncio.to_thread(canonicalize, deck, svc.cards)
    else:
        deck = Deck(
            name=body.name or "Untitled",
            commanders=[DeckCard.from_dict(c if isinstance(c, str) else c.model_dump()) for c in body.commanders],
            mainboard=[DeckCard.from_dict(c.model_dump()) for c in body.mainboard],
            deck_id=body.deck_id or Deck(name="x").deck_id,
        )
    if before is not None:
        # A save replaces the whole document, and none of the four shapes carries
        # the Moxfield link or the token-art overrides — so editing a linked deck
        # in the builder would quietly unlink it. Keep both unless this save
        # brought its own (a paste that is a Moxfield link sets `source`).
        deck.source = deck.source or before.source
        deck.token_art = deck.token_art or before.token_art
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


# ---- Moxfield (docs/decks.md "Moxfield sync") ----


@router.post("/decks/{deck_id}/moxfield")
async def link_moxfield(deck_id: str, body: MoxfieldLink, ident: Ident, svc: Svc) -> S.Deck:
    """Link this deck to the Moxfield deck it is maintained on (its URL or
    bare public id), or unlink it with an empty `url`. Nothing is fetched
    here — Sync does that."""
    deck = own_deck(svc, deck_id, ident)
    if body.url.strip():
        public_id = moxfield.public_id(body.url)
        if not public_id:
            raise HTTPException(400, "That isn't a Moxfield deck link (moxfield.com/decks/…).")
        deck.source = {"moxfield": public_id}
    else:
        deck.source = {}
    svc.decks.save(deck)
    return {**deck.to_dict(), "validation": validate(deck, svc.cards)}


@router.post("/decks/{deck_id}/moxfield/sync")
async def sync_moxfield(deck_id: str, ident: Ident, svc: Svc) -> S.DeckSync:
    """Re-read a linked deck from Moxfield and save it over the same
    `deck_id`, reporting the cards in and out. A Moxfield that won't answer
    leaves the stored list exactly as it was."""
    before = own_deck(svc, deck_id, ident)
    public_id = before.source.get("moxfield")
    if not public_id:
        raise HTTPException(400, "This deck isn't linked to Moxfield.")
    deck = await moxfield_deck(svc, public_id, ident, before.name)
    deck.deck_id = before.deck_id
    deck.user_id = ident.user_id
    deck.token_art = before.token_art
    svc.decks.save(deck)
    return {
        **deck.to_dict(),
        "validation": validate(deck, svc.cards),
        "diff": moxfield.diff(before, deck),
    }


# ---- precons as decks (the read-only view; the list is in routes/cards.py) ----


@router.get("/precons/{precon_id}")
async def get_precon(precon_id: str, svc: Svc) -> S.PreconDeck:
    """One bundled precon in the deck shape, so the deckbuilder can open it
    read-only and clone from there (`docs/decks.md` "Precons"). Nothing is
    stored: the `deck_id` is the `precon_id`, and the deck is yours only once
    you clone it."""
    precon, deck = await asyncio.to_thread(precon_deck, svc, precon_id)
    deck.deck_id = precon_id
    return {**deck.to_dict(), "validation": validate(deck, svc.cards), "strategy": precon["strategy"]}


# ---- opponent decks: the golden registry, and the decks generated before it ----


@router.get("/ai-decks")
async def list_ai_decks(svc: Svc) -> S.AIDecks:
    """Every opponent deck a seat can be given: the curated golden decks from
    the repo first (`golden: true`), then what was generated while generation
    was a panel (docs/golden-decks.md)."""
    return {"decks": [*svc.golden.list(svc.cards.get), *svc.ai_decks.list()]}


@router.get("/ai-decks/{deck_id}")
async def get_ai_deck(deck_id: str, svc: Svc) -> S.AIDeckRecord:
    record = svc.ai_deck(deck_id)
    if record is None:
        raise HTTPException(404, "AI deck not found")
    return record


@router.post("/ai-decks")
async def create_ai_deck(ident: Owner, svc: Svc, body: AIDeckCreate | None = None) -> S.AIDeckRecord:
    """Draft one deck at the requested bracket, on the box, for the owner only.
    Deck generation is not a player-facing feature (owner decision,
    2026-09-16): the way a deck reaches a game is the golden registry, and the
    way one gets there is `python -m fullpod_server.deck_gen` on a machine
    where its output can be reviewed and committed. This route is what is
    left — the same draft against the box's own card index, for the owner
    working locally, never a route a player's click can reach."""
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
    if svc.golden.get(deck_id) is not None:
        raise HTTPException(409, "A golden deck lives in the repo: delete its file in server/data/golden and deploy.")
    return {"deleted": svc.ai_decks.delete(deck_id)}


# ---- make this deck stronger (docs/deck-strengthen.md) ----


def _strengthen_args(svc: Services, deck: Deck, bracket: int | None, goal: str) -> tuple[int, str, str]:
    """(bracket, goal, cache key) for one pass: the bracket asked for, else the
    estimator's reading of this list — never higher unasked."""
    if bracket is None:
        bracket = estimate_bracket(entries_of(deck), svc.cards.get)["bracket"]
    if bracket not in range(1, 6):
        raise HTTPException(400, "bracket must be 1-5")
    goal = clean_goal(goal)
    return bracket, goal, request_hash(entries_of(deck), bracket, goal)


@router.get("/decks/{deck_id}/strengthen")
async def get_strengthen(deck_id: str, ident: Ident, svc: Svc) -> S.Strengthen:
    """The newest report about this deck as it now stands — whatever bracket or
    goal it was asked with — or 404. Never generates, never spends; a deck
    edited since its report is a miss, because old advice is worse than none."""
    deck = own_deck(svc, deck_id, ident)
    data = await asyncio.to_thread(latest_for, deck_id, entries_of(deck))
    if data is None:
        raise HTTPException(404, "no report yet")
    return data


@router.post("/decks/{deck_id}/strengthen")
async def post_strengthen(deck_id: str, body: StrengthenRequest, ident: Ident, svc: Svc) -> S.Strengthen:
    """The cached report, or one generated now: one `draft`-tier call charged
    to the caller. Advice only — the deck is never edited here; the player
    applies swaps in the builder and saves. `409` while a pass for this deck
    runs, `403` for a free plan, `402` without the credit (docs/credits.md)."""
    deck = own_deck(svc, deck_id, ident)
    bracket, goal, key = _strengthen_args(svc, deck, body.bracket, body.goal)
    if await asyncio.to_thread(cached_strengthen, deck_id, key) is None:
        require_llm(ident)
        check_budget(svc, ident, "strengthen")
    try:
        with only_one(deck_id):
            return await asyncio.to_thread(
                strengthen_deck, deck, svc.cards, bracket=bracket, goal=goal, user=ident.user_id
            )
    except Busy as exc:
        raise HTTPException(409, "this deck is already being looked at — give it a moment") from exc
