"""Game review (docs/game-review.md): an LLM after-action report on a
finished game, for one of its human seats. Participants only — the
transcript carries that seat's hand — and finished games only; the
review is generation, so the plan and budget gates apply and the ledger
records it as `kind: review`."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException

from fullpod_server import llm
from fullpod_server import shapes as S
from fullpod_server.auth import Identity
from fullpod_server.deps import Ident, Svc, check_budget, require_llm
from fullpod_server.history import is_participant
from fullpod_server.models import ReviewRequest
from fullpod_server.review import cached_review, gameplan_for, review_game
from fullpod_server.routes.games import history_visible, load_events
from fullpod_server.services import Services

router = APIRouter(prefix="/api")


def _record(svc: Services, game_id: str, ident: Identity) -> tuple[Path, dict]:
    game = svc.registry.get(game_id)
    if game is not None and game.running:
        raise HTTPException(409, "the game is still running — review it when it's over")
    summary = history_visible(svc, game_id, ident)
    if not ident.is_owner and not is_participant(summary, ident.user_id):
        raise HTTPException(403, "only the people who played this game can review it")
    return svc.data_dir / game_id, summary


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


def _cached(game_dir: Path, seat: str) -> dict | None:
    """The cached review by the model this server would review with (the
    cache is keyed by model: another provider's review is another file)."""
    model = llm.model_for("review")
    return cached_review(game_dir, seat, model) if model else None


@router.get("/games/{game_id}/review")
async def get_review(game_id: str, ident: Ident, svc: Svc, seat: str | None = None) -> S.Review:
    """The cached review for a seat, or 404 — never generates."""
    game_dir, summary = _record(svc, game_id, ident)
    data = _cached(game_dir, _seat(summary, ident, seat))
    if data is None:
        raise HTTPException(404, "no review yet")
    return data


@router.post("/games/{game_id}/review")
async def post_review(game_id: str, body: ReviewRequest, ident: Ident, svc: Svc) -> S.Review:
    """Generate (or return the cached) review: one `review`-tier call, charged
    to the caller; 409 while the game runs, 403 for a watcher or a free plan,
    402 past a budget."""
    game_dir, summary = _record(svc, game_id, ident)
    which = _seat(summary, ident, body.seat)
    force = body.force and ident.is_owner
    if force or _cached(game_dir, which) is None:
        require_llm(ident)
        check_budget(svc, ident)
    events = await asyncio.to_thread(load_events, svc, game_id)
    return await asyncio.to_thread(
        review_game, game_dir, events, which, gameplan=gameplan_for(events, which), user=ident.user_id, force=force
    )
