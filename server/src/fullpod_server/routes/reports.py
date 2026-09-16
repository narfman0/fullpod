"""Problem reports: filing (capture), the queue a consumer works, the
owner's approval and the reporter's verify (docs/app-health.md)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from fullpod_server import reports as rp
from fullpod_server.deps import Ident, Owner, Svc, public_url
from fullpod_server.models import Approve, NoteIn, ReportIn, ReportPatch, Verify
from fullpod_server.oplog import log_event
from fullpod_server.routes.games import history_visible, load_events
from fullpod_server.services import Services

logger = logging.getLogger("fullpod_server.app")
router = APIRouter(prefix="/api/reports")


async def _after_state_change(svc: Services, rec: dict, request: Request) -> None:
    """Tell the reporter (on_dev / fixed) and the webhook; never fail the request."""
    msg = rp.reporter_message(rec, public_url(request))
    if msg is not None:
        user = svc.users.get(str(rec.get("user_id") or ""))
        email = (user or {}).get("email")
        if email:
            try:
                await asyncio.to_thread(svc.links.sender.notify, email, *msg)
            except Exception:
                logger.exception("report notice failed (%s)", rec["id"])
    if svc.report_webhook:
        await asyncio.to_thread(rp.post_webhook, svc.report_webhook, rec)


def _or_404(rec: dict | None) -> dict:
    if rec is None:
        raise HTTPException(404, "unknown report")
    return rec


@router.get("")
async def report_queue(_: Owner, svc: Svc, state: str = "new", limit: int = 50) -> JSONResponse:
    """The work queue, oldest first, each item with its full capture."""
    if state not in rp.STATES:
        raise HTTPException(400, f"state must be one of {', '.join(rp.STATES)}")
    rows = await asyncio.to_thread(rp.queue, svc.data_dir, state, max(1, min(limit, 200)))
    return JSONResponse({"reports": rows})


@router.get("/mine")
async def my_reports(ident: Ident, svc: Svc) -> JSONResponse:
    rows = await asyncio.to_thread(rp.list_reports, svc.data_dir, 100, user_id=ident.user_id)
    return JSONResponse({"reports": rows})


@router.get("/{report_id}")
async def get_report(report_id: str, ident: Ident, svc: Svc) -> JSONResponse:
    rec = _or_404(await asyncio.to_thread(rp.load_report, svc.data_dir, report_id))
    if not ident.is_owner and rec.get("user_id") != ident.user_id:
        raise HTTPException(404, "unknown report")
    return JSONResponse(rec)


@router.patch("/{report_id}")
async def patch_report(report_id: str, body: ReportPatch, request: Request, ident: Owner, svc: Svc) -> JSONResponse:
    """state / labels / external_ref. Transitions are validated (no
    `fixed` from `new`), timestamped and logged as `report.state`."""
    rec = None
    if body.labels is not None or body.external_ref is not None:
        rec = _or_404(
            await asyncio.to_thread(
                rp.patch, svc.data_dir, report_id, labels=body.labels, external_ref=body.external_ref
            )
        )
    if body.state is not None:
        try:
            rec = _or_404(await asyncio.to_thread(rp.set_state, svc.data_dir, report_id, body.state, by=ident.user_id))
        except rp.Transition as e:
            raise HTTPException(409, str(e)) from e
        await _after_state_change(svc, rec, request)
    if rec is None:
        rec = _or_404(await asyncio.to_thread(rp.load_report, svc.data_dir, report_id))
    return JSONResponse(rp.summary(rec))


@router.post("/{report_id}/notes")
async def add_report_note(report_id: str, body: NoteIn, ident: Owner, svc: Svc) -> JSONResponse:
    if not body.text.strip():
        raise HTTPException(400, "text required")
    rec = _or_404(await asyncio.to_thread(rp.add_note, svc.data_dir, report_id, author=ident.user_id, text=body.text))
    return JSONResponse(rp.summary(rec))


@router.post("/{report_id}/approve")
async def approve_report(report_id: str, body: Approve, request: Request, ident: Owner, svc: Svc) -> JSONResponse:
    """The owner's one action: approved, with `ship` = also push to dev."""
    try:
        rec = _or_404(
            await asyncio.to_thread(rp.set_state, svc.data_dir, report_id, "approved", by=ident.user_id, ship=body.ship)
        )
    except rp.Transition as e:
        raise HTTPException(409, str(e)) from e
    await _after_state_change(svc, rec, request)
    return JSONResponse(rp.summary(rec))


@router.post("/{report_id}/verify")
async def verify_report(report_id: str, body: Verify, request: Request, ident: Ident, svc: Svc) -> JSONResponse:
    """The reporter's answer to "test this": fixed, or back to new with why."""
    rec = _or_404(await asyncio.to_thread(rp.load_report, svc.data_dir, report_id))
    if not ident.is_owner and rec.get("user_id") != ident.user_id:
        raise HTTPException(404, "unknown report")
    try:
        rec = _or_404(
            await asyncio.to_thread(
                rp.verify, svc.data_dir, report_id, worked=body.worked, by=ident.user_id, note=body.note
            )
        )
    except rp.Transition as e:
        raise HTTPException(409, str(e)) from e
    await _after_state_change(svc, rec, request)
    return JSONResponse(rp.summary(rec))


@router.post("")
async def report_problem(body: ReportIn, request: Request, ident: Ident, svc: Svc) -> JSONResponse:
    """Report a problem (in game, from History) or an idea (no game): the
    server captures the step the reporter was on, the recent events, the
    pending decision and the game's provenance so the report reproduces
    itself and outlives the game's logs (docs/app-health.md)."""
    game_id = body.game_id or None
    game = svc.registry.get(game_id) if game_id else None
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
        game_dir = svc.data_dir / game_id
    elif game_id:
        history_visible(svc, game_id, ident)
        game_dir = svc.data_dir / game_id
        all_events = await asyncio.to_thread(load_events, svc, game_id)
    # The window ends at the step the reporter was looking at (a replay
    # scrubbed back, a report filed after the fact), else at the end.
    step = rp.report_step(body.model_dump())
    seq = step.get("event_seq")
    if isinstance(seq, int):
        upto = [e for e in all_events if int(e.get("seq", -1)) <= seq]
        events = (upto or all_events)[-50:]
    else:
        events = all_events[-50:]
    rec = await asyncio.to_thread(
        rp.save_report,
        svc.data_dir,
        game_id=game_id,
        user_id=ident.user_id,
        reporter=ident.name or (ident.email or "").split("@")[0] or ident.user_id,
        seat=body.seat or None,
        note=body.note,
        expected=body.expected,
        category=body.category,
        cards=body.cards,
        step=step,
        events=events,
        pending=pending,
        provenance=rp.report_provenance(all_events, game_dir) if game_id else None,
        console=body.console,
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
