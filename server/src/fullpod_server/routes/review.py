"""Game review (docs/game-review.md): an LLM after-action report on a
finished game, for one of its human seats. Participants only — the
transcript carries that seat's hand — and finished games only; the
review is generation, so the plan and budget gates apply and the ledger
records it as `kind: review`. Paid for, so kept with the account
(`GET /api/me/reviews`) whatever happens to the game's logs."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from fullpod_server import llm
from fullpod_server import shapes as S
from fullpod_server.archive import FetchFailed
from fullpod_server.auth import Identity
from fullpod_server.deps import Ident, Svc, check_budget, require_llm
from fullpod_server.history import is_participant, summarize_game
from fullpod_server.models import ReviewRequest
from fullpod_server.review import cached_review, gameplan_for, review_game, reviews_by
from fullpod_server.routes.games import load_events, visible_record
from fullpod_server.services import Services

router = APIRouter(prefix="/api")


async def _record(svc: Services, game_id: str, ident: Identity) -> dict:
    game = svc.registry.get(game_id)
    if game is not None and game.running:
        raise HTTPException(409, "the game is still running — review it when it's over")
    summary = await visible_record(svc, game_id, ident)
    if not ident.is_owner and not is_participant(summary, ident.user_id):
        raise HTTPException(403, "only the people who played this game can review it")
    if not summary.get("finished"):
        # A paused, parked or crashed game is played on: its whole record —
        # every seat's hand — is not anyone's to read yet (#111), and the
        # review reads it whole.
        raise HTTPException(409, "the game isn't over — review it when it's over")
    return summary


def _seat(summary: dict, ident: Identity, wanted: str | None) -> str:
    """The seat to review: the one asked for, else the caller's, else the
    host's. Must be a human seat — the rubric is for a player."""
    humans = list(summary.get("human_seats") or ["You"])
    people = summary.get("seat_people") or {}
    mine = next((s for s, who in people.items() if who == ident.user_id), None)
    seat = wanted or mine or "You"
    if seat not in humans:
        raise HTTPException(400, f"not a human seat: {seat}")
    return seat


def _cached(game_id: str, seat: str) -> dict | None:
    """The stored review by the model this server would review with (the
    key includes the model: another provider's review is another document)."""
    model = llm.model_for("review")
    return cached_review(game_id, seat, model) if model else None


@router.get("/games/{game_id}/review")
async def get_review(game_id: str, ident: Ident, svc: Svc, seat: str | None = None) -> S.Review:
    """The stored review for a seat, or 404 — never generates."""
    summary = await _record(svc, game_id, ident)
    data = _cached(game_id, _seat(summary, ident, seat))
    if data is None:
        raise HTTPException(404, "no review yet")
    return data


@router.get("/me/reviews")
async def my_reviews(ident: Ident, svc: Svc) -> S.MyReviews:
    """Every review you paid for, newest first, each with its game's row
    while the game exists (a deleted game leaves the review): the index's
    summary, so a list of reviews fetches nothing from the bucket; a game
    the index doesn't know is read from its directory, as before it."""
    rows = await asyncio.to_thread(reviews_by, ident.user_id)
    out = []
    for r in rows:
        game = await asyncio.to_thread(_game_row, svc, r["game_id"])
        out.append({"review": r, "game": game})
    return {"reviews": out}


def _game_row(svc: Services, game_id: str) -> dict | None:
    row = svc.registry.index.get(game_id) if svc.registry.index is not None else None
    if row is not None and row.get("summary") is not None and not svc.registry.live(game_id):
        return dict(row["summary"])
    try:
        return summarize_game(svc.game_dir(game_id))
    except FetchFailed:
        return None


@router.post("/games/{game_id}/review")
async def post_review(game_id: str, body: ReviewRequest, ident: Ident, svc: Svc) -> S.Review:
    """Generate (or return the cached) review: one `review`-tier call, charged
    to the caller; 409 while the game runs, 403 for a watcher or a free plan,
    402 without the credit to pay for it (docs/credits.md), 429 past the
    hourly count of them."""
    summary = await _record(svc, game_id, ident)
    which = _seat(summary, ident, body.seat)
    force = body.force and ident.is_owner
    if not force:
        # A stored review is a document read: the record is read (whole) only
        # to write a new one, which the gates below charge (#132).
        stored = await asyncio.to_thread(_cached, game_id, which)
        if stored is not None:
            return stored
    require_llm(ident)
    check_budget(svc, ident, "review")
    svc.require_generation_room(ident, "review")

    def generate() -> dict:
        events = load_events(svc, game_id)
        return review_game(
            game_id, events, which, gameplan=gameplan_for(events, which), user=ident.user_id, force=force
        )

    return await asyncio.to_thread(generate)
