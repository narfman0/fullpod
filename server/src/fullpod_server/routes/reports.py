"""Problem reports: filing (capture), the queue a consumer works, the
owner's approval and the reporter's verify (docs/app-health.md)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from fullpod_server import board_delta
from fullpod_server import reports as rp
from fullpod_server import shapes as S
from fullpod_server.archive import valid_id
from fullpod_server.deps import Ident, Owner, Svc, public_url
from fullpod_server.history import is_participant
from fullpod_server.models import NoteIn, ReportIn, ReportPatch, Verify
from fullpod_server.oplog import log_event
from fullpod_server.routes.games import load_events, visible_record
from fullpod_server.services import Services

logger = logging.getLogger("fullpod_server.app")
router = APIRouter(prefix="/api/reports")


async def _after_state_change(svc: Services, rec: dict, request: Request, *, by_owner: bool) -> None:
    """Tell the reporter and the webhook; never fail the request. The
    reporter hears only when the owner closed their report, once per report,
    unless they turned the emails off: their own verify is never a mail, so
    nothing a reporter does on their own sends one (#121)."""
    msg = rp.reporter_message(rec, public_url(request)) if by_owner else None
    if msg is not None:
        user = svc.users.get(str(rec.get("user_id") or ""))
        email = (user or {}).get("email")
        if email and rp.report_emails(user) and await asyncio.to_thread(svc.reports.claim_closing_notice, rec["id"]):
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
async def report_queue(_: Owner, svc: Svc, state: str = "new", limit: int = 50) -> S.ProblemReportRecords:
    """The work queue, oldest first, each item with its full capture."""
    if state not in rp.STATES:
        raise HTTPException(400, f"state must be one of {', '.join(rp.STATES)}")
    rows = await asyncio.to_thread(svc.reports.queue, state, max(1, min(limit, 200)))
    return {"reports": rows}


@router.get("/mine")
async def my_reports(ident: Ident, svc: Svc) -> S.ProblemReports:
    rows = await asyncio.to_thread(svc.reports.list, 100, user_id=ident.user_id)
    return {"reports": rows}


# The capture: what reproduces the problem, kept whole for the owner. It
# reads past the reporter's seat — every board with its hand, the pending
# decisions, the seed and every seat's decklist — so the reporter's own read
# of the record leaves it out (#112).
CAPTURE_FIELDS = ("events", "pending", "provenance", "perf")


def reporter_view(rec: dict) -> dict:
    """A report as its reporter reads it back: what they wrote and where it
    stands, the capture emptied (`CAPTURE_FIELDS`)."""
    out = {k: v for k, v in rec.items() if k not in CAPTURE_FIELDS}
    return {**out, "events": [], "pending": [], "provenance": {}}


@router.get("/{report_id}")
async def get_report(report_id: str, ident: Ident, svc: Svc) -> S.ProblemReportRecord:
    """The whole record for the owner; the reporter's own without the
    capture (`reporter_view`)."""
    rec = _or_404(await asyncio.to_thread(svc.reports.load, report_id))
    if ident.is_owner:
        return rec
    if rec.get("user_id") != ident.user_id:
        raise HTTPException(404, "unknown report")
    return reporter_view(rec)


@router.patch("/{report_id}")
async def patch_report(report_id: str, body: ReportPatch, request: Request, ident: Owner, svc: Svc) -> S.ProblemReport:
    """state / labels / external_ref. Transitions are validated (no
    `fixed` from `new`), timestamped and logged as `report.state`."""
    rec = None
    if body.labels is not None or body.external_ref is not None:
        rec = _or_404(
            await asyncio.to_thread(svc.reports.patch, report_id, labels=body.labels, external_ref=body.external_ref)
        )
    if body.state is not None:
        try:
            rec = _or_404(await asyncio.to_thread(svc.reports.set_state, report_id, body.state, by=ident.user_id))
        except rp.Transition as e:
            raise HTTPException(409, str(e)) from e
        await _after_state_change(svc, rec, request, by_owner=True)
    if rec is None:
        rec = _or_404(await asyncio.to_thread(svc.reports.load, report_id))
    return rp.summary(rec)


@router.post("/{report_id}/notes")
async def add_report_note(report_id: str, body: NoteIn, ident: Owner, svc: Svc) -> S.ProblemReport:
    if not body.text.strip():
        raise HTTPException(400, "text required")
    rec = _or_404(await asyncio.to_thread(svc.reports.add_note, report_id, author=ident.user_id, text=body.text))
    return rp.summary(rec)


@router.post("/{report_id}/verify")
async def verify_report(report_id: str, body: Verify, request: Request, ident: Ident, svc: Svc) -> S.ProblemReport:
    """The reporter's answer once something was done: closed, or back to no
    status with why. Taken only when it moves a report the owner has moved
    (409 otherwise), and never a mail to the reporter."""
    rec = _or_404(await asyncio.to_thread(svc.reports.load, report_id))
    if not ident.is_owner and rec.get("user_id") != ident.user_id:
        raise HTTPException(404, "unknown report")
    try:
        rec = _or_404(
            await asyncio.to_thread(svc.reports.verify, report_id, worked=body.worked, by=ident.user_id, note=body.note)
        )
    except rp.Transition as e:
        raise HTTPException(409, str(e)) from e
    await _after_state_change(svc, rec, request, by_owner=ident.is_owner)
    return rp.summary(rec)


# How many reports one account files (#126): each copies up to a few hundred
# KB of capture into the store and lands in the owner's queue, so an account
# files at most REPORTS_PER_HOUR an hour and holds at most OPEN_REPORTS_MAX
# open at once — far over a tester's real use. The owner is not limited.
REPORTS_PER_HOUR = 10
OPEN_REPORTS_MAX = 20


def _refuse_past_limits(svc: Services, ident) -> None:
    """429 when the account has too many open reports or filed too many in
    the last hour. Blocking (store reads and a write): call it off the loop.
    The open count first, so a refusal leaves no rate hit behind."""
    if ident.is_owner:
        return
    if len(svc.reports.list(OPEN_REPORTS_MAX, user_id=ident.user_id)) >= OPEN_REPORTS_MAX:
        raise HTTPException(429, f"You have {OPEN_REPORTS_MAX} open reports — wait for some to be closed first")
    if svc.links.limited(f"report:{ident.user_id}", REPORTS_PER_HOUR, 3600):
        raise HTTPException(429, f"That's {REPORTS_PER_HOUR} reports this hour — try again later")


@router.post("")
async def report_problem(body: ReportIn, request: Request, ident: Ident, svc: Svc) -> S.ReportFiled:
    """Report a problem (in game, from History) or an idea (no game): the
    server captures the step the reporter was on, the recent events, the
    pending decision and the game's provenance so the report reproduces
    itself and outlives the game's logs (docs/app-health.md)."""
    game_id = body.game_id or None
    if game_id is not None and not valid_id(game_id):
        raise HTTPException(404, "unknown game")
    await asyncio.to_thread(_refuse_past_limits, svc, ident)
    game = svc.registry.get(game_id) if game_id else None
    game_dir: Path | None = None
    live: list = []  # a live game's events, as they stand (dicts made in the thread below)
    all_events: list[dict] = []
    pending: list[dict] = []
    if game is not None:
        if not ident.is_owner and ident.user_id not in game.seat_people().values() and game.owner != ident.user_id:
            raise HTTPException(404, "unknown game")
        live = game.stream.snapshot()
        pending = [
            {"request_id": rid, "seat": seat}
            for rid, seat in game.router._seats.items()
            if not game.router._pending[rid].done()
        ]
        game_dir = svc.data_dir / game_id
    elif game_id:
        # A finished game only in the bucket is fetched here: the capture
        # copies its stream's window and its .dck files. Only someone who
        # played it (or the owner) reports on a game: a public game is
        # readable by anyone, its capture is not (#112).
        summary = await visible_record(svc, game_id, ident)
        if not ident.is_owner and not is_participant(summary, ident.user_id):
            raise HTTPException(404, "unknown game")
        game_dir = await asyncio.to_thread(svc.game_dir, game_id)
        all_events = await asyncio.to_thread(load_events, svc, game_id)
    step = rp.report_step(body.model_dump())

    def capture() -> tuple[dict, list[dict]]:
        # Every pass over the whole stream here is in this thread, never on
        # the loop (#132): a live game's events become dicts, the window is
        # cut, the provenance and perf are read.
        stream = [e.to_dict() for e in live] if game is not None else all_events
        # The window ends at the step the reporter was looking at (a replay
        # scrubbed back, a report filed after the fact), else at the end.
        seq = step.get("event_seq")
        upto = [e for e in stream if int(e.get("seq", -1)) <= seq] if isinstance(seq, int) else []
        scoped = upto or stream
        # The engine's timings ride in their own field; the window is what happened.
        events = [e for e in scoped if e.get("type") not in rp.PERF_TYPES][-50:]
        # Boards are deltas (#76): the window's first board per seat goes in
        # whole, so the capture reads without the stream before it.
        events = board_delta.whole_first(scoped, events)
        rec = svc.reports.save(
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
            provenance=rp.report_provenance(stream, game_dir) if game_id else None,
            perf=rp.report_perf(scoped) if game_id else None,
            console=body.console,
            client=request.headers.get("user-agent", ""),
        )
        return rec, events

    rec, events = await asyncio.to_thread(capture)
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
    return {"id": rec["id"], "game_id": game_id, "events": len(events)}
