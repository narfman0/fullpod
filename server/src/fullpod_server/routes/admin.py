"""Owner-only: feature flags, the allowlist, users, plans and roles, pending links,
health / metrics / alerts, and the admin view of problem reports
(docs/soft-launch-auth.md, docs/app-health.md)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from fullpod_server import patreon
from fullpod_server import shapes as S
from fullpod_server.auth import PasteSender, effective_plan, owner_email
from fullpod_server.credits import credits
from fullpod_server.deps import Owner, Svc
from fullpod_server.features import llm_enabled
from fullpod_server.health import alerts, metrics
from fullpod_server.models import CreditGrant, EmailIn, FlagSet, NoticeIn, PlanIn, RoleIn
from fullpod_server.usage import ledger

router = APIRouter(prefix="/api/admin")


@router.get("/flags")
async def admin_flags(_: Owner, svc: Svc) -> S.FeatureFlags:
    return {"flags": svc.flags.list()}


@router.post("/flags/{key}")
async def admin_set_flag(key: str, body: FlagSet, ident: Owner, svc: Svc) -> S.FeatureFlag:
    try:
        value = body.value if body.value is not None else body.enabled
        return svc.flags.set(key, value, by=ident.email or ident.user_id)
    except KeyError:
        raise HTTPException(404, f"unknown flag {key!r}") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/allowlist")
async def admin_allowlist(_: Owner, svc: Svc) -> S.Emails:
    return {"emails": svc.allowlist.emails()}


@router.post("/allowlist")
async def admin_allow(body: EmailIn, _: Owner, svc: Svc) -> S.Emails:
    email = body.email.strip().lower()
    if "@" not in email:
        raise HTTPException(400, "email required")
    return {"emails": svc.allowlist.add(email)}


@router.delete("/allowlist/{email}")
async def admin_disallow(email: str, _: Owner, svc: Svc) -> S.Emails:
    return {"emails": svc.allowlist.remove(email)}


@router.post("/users/{user_id}/plan")
async def admin_set_plan(user_id: str, body: PlanIn, _: Owner, svc: Svc) -> S.PlanSet:
    try:
        user = svc.users.set_plan(user_id, body.plan.lower())
    except AssertionError as exc:
        raise HTTPException(400, str(exc)) from exc
    if user is None:
        raise HTTPException(404, "unknown user")
    return {"user_id": user_id, "plan": effective_plan(user)}


@router.post("/users/{user_id}/role")
async def admin_set_role(user_id: str, body: RoleIn, _: Owner, svc: Svc) -> S.RoleSet:
    """friend or tester (a tester keeps LLM features under `llm_owner_only`); the owner's row is refused."""
    try:
        user = svc.users.set_role(user_id, body.role.lower())
    except AssertionError as exc:
        raise HTTPException(400, str(exc)) from exc
    if user is None:
        raise HTTPException(404, "unknown user, or the owner")
    return {"user_id": user_id, "role": user["role"]}


# ---- credits (docs/credits.md): the owner grants, the CLI and the Admin page speak this ----


def _account(user: dict) -> dict:
    return {
        "user_id": user["user_id"],
        "name": user.get("name") or "",
        "email": user.get("email") or "",
        "plan": effective_plan(user),
        "balance_usd": round(credits().balance_usd(user["user_id"]), 4),
        "month_charged_usd": round(credits().month_charged_usd(user["user_id"]), 4),
    }


@router.get("/credits")
async def admin_credits(_: Owner, svc: Svc) -> S.CreditAccounts:
    """Every account's balance — what we owe, one line each."""
    return {"accounts": [_account(u) for u in await asyncio.to_thread(svc.users.list)]}


@router.get("/credits/{user_id}")
async def admin_credit_account(user_id: str, _: Owner, svc: Svc) -> S.CreditAccountView:
    """One account's balance and its whole ledger, newest first."""
    user = svc.users.get(user_id)
    if user is None:
        raise HTTPException(404, "unknown user")
    entries = await asyncio.to_thread(credits().rows, user_id)
    return {"account": _account(user), "entries": list(reversed(entries))}


@router.post("/credits/{user_id}")
async def admin_grant_credit(user_id: str, body: CreditGrant, ident: Owner, svc: Svc) -> S.CreditAccountView:
    """Grant credit (or, with a negative amount, take it back as an
    `adjust`). The row records who posted it and why."""
    user = svc.users.get(user_id)
    if user is None:
        raise HTTPException(404, "unknown user")
    if not body.usd:
        raise HTTPException(400, "usd must not be zero")
    reason = body.reason or "grant"
    if reason not in ("grant", "purchase", "refund", "adjust"):
        # An append-only ledger cannot correct a row later, so a reason we do
        # not recognise is a refusal, never a quiet rewrite to "grant".
        raise HTTPException(400, "reason must be one of grant, purchase, refund, adjust")
    await asyncio.to_thread(
        credits().grant, user_id, body.usd, reason=reason, ref=body.note or None, by=ident.email or ident.user_id
    )
    entries = await asyncio.to_thread(credits().rows, user_id)
    return {"account": _account(user), "entries": list(reversed(entries))}


@router.get("/pending-links")
async def admin_pending(_: Owner, svc: Svc) -> S.PendingLinks:
    sender = svc.links.sender
    return {"links": sender.pending() if isinstance(sender, PasteSender) else [], "sender": sender.kind}


@router.post("/notice")
async def admin_notice(body: NoticeIn, _: Owner, svc: Svc) -> S.NoticeSent:
    """Email the owner a notice. The scheduled triage has no other way to reach
    them — it opens its pull requests with the owner's own token, and GitHub
    never notifies anyone of their own action (`docs/app-health.md` "Being
    told"). Without a mail provider the notice goes to the log and the Admin
    page, like a magic link does, so a caller never has to ask which it is.
    The subject and body are the caller's; this route only addresses them."""
    subject, text = body.subject.strip(), body.text.strip()
    if not subject or not text:
        raise HTTPException(400, "subject and text required")
    to = owner_email()
    if not to:  # the server refuses to start without it, so this is belt and braces
        raise HTTPException(503, "FULLPOD_OWNER_EMAIL is unset")
    sender = svc.links.sender
    # Resend is a blocking urllib POST; every other slow call in here is
    # threaded the same way.
    await asyncio.to_thread(sender.notify, to, subject, text)
    return {"to": to, "sender": sender.kind}


@router.get("/users")
async def admin_users(_: Owner, svc: Svc) -> S.AdminUsers:
    spend = (await asyncio.to_thread(ledger().summary))["by_user"] if llm_enabled() else {}
    rows = [
        {
            **{k: v for k, v in u.items() if k not in ("password", "patreon")},
            "plan": effective_plan(u),
            "patreon": patreon.public_link(u),
            "total_usd": spend.get(u["user_id"], 0.0),
            "credits_usd": credits().balance_usd(u["user_id"]),
            **ledger().user_summary(u["user_id"]),
        }
        for u in svc.users.list()
    ]
    return {"users": rows}


@router.get("/requests")
async def admin_requests(_: Owner, svc: Svc) -> S.AccessRequests:
    return {"requests": svc.links.store.rows("access_requests")[-200:]}


# ---- health (docs/app-health.md) ----


@router.get("/health")
async def admin_health(_: Owner, svc: Svc) -> S.HealthView:
    h = await asyncio.to_thread(svc.health)
    usage = await asyncio.to_thread(ledger().summary) if llm_enabled() else {}
    sender = svc.links.sender
    return {
        **h,
        "alerts": alerts(h, usage),
        "usage": usage,
        "notices": sender.notices() if isinstance(sender, PasteSender) else [],
    }


@router.get("/metrics")
async def admin_metrics(_: Owner, svc: Svc, days: int = 14) -> S.MetricsView:
    rows = ledger().rows()
    return await asyncio.to_thread(
        metrics, svc.registry.index, rows, live_ids=set(svc.registry.games), days=max(1, min(days, 90))
    )


@router.get("/alerts")
async def admin_alerts(_: Owner, svc: Svc) -> S.Alerts:
    """The lobby banner for the owner: cheap enough to poll."""
    h = await asyncio.to_thread(svc.health)
    usage = await asyncio.to_thread(ledger().summary) if llm_enabled() else {}
    return {"alerts": alerts(h, usage)}


@router.get("/engine-log")
async def admin_engine_log(_: Owner, lines: int = 200) -> S.EngineLog:
    """The tail of `$FULLPOD_HOME/engine/seat-host.log` (the JVM's stdout and
    stderr), bounded: `client.py engine-log` reads it instead of `fly ssh`."""
    from fullpod_server.seat_engine import engine_log_path, tail_log

    return await asyncio.to_thread(tail_log, engine_log_path(), lines)


@router.get("/reports")
async def admin_reports(_: Owner, svc: Svc) -> S.ProblemReports:
    return {"reports": await asyncio.to_thread(svc.reports.list)}


@router.get("/reports/{report_id}")
async def admin_report(report_id: str, _: Owner, svc: Svc) -> S.ProblemReportRecord:
    rec = await asyncio.to_thread(svc.reports.load, report_id)
    if rec is None:
        raise HTTPException(404, "unknown report")
    return rec


@router.get("/reports/{game_id}/{report_id}")
async def admin_report_legacy(game_id: str, report_id: str, _: Owner, svc: Svc) -> S.ProblemReportRecord:
    """The address reports filed before 2026-09-16 had (they lived under
    their game's dir); kept so an old link still opens the report."""
    rec = await asyncio.to_thread(svc.reports.load, report_id)
    if rec is None or rec.get("game_id") != game_id:
        raise HTTPException(404, "unknown report")
    return rec
