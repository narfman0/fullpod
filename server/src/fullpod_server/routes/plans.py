"""Plans and the Patreon link (docs/plans.md, docs/patreon.md): the plans
sheet's data, linking and unlinking, the OAuth callback and the webhook."""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from fullpod_server import patreon, plans
from fullpod_server import shapes as S
from fullpod_server.deps import Ident, Svc, identity_or_none, public_url
from fullpod_server.oplog import log_event

logger = logging.getLogger("fullpod_server.app")
router = APIRouter()

CALLBACK_PATH = "/auth/patreon/callback"


def _redirect_uri(request: Request) -> str:
    return public_url(request).rstrip("/") + CALLBACK_PATH


@router.get("/api/plans")
async def get_plans() -> S.Plans:
    return plans.catalog()


@router.post("/api/patreon/link")
async def patreon_link(ident: Ident, request: Request) -> S.PatreonAuthorize:
    """Where to send the browser to link this account: Patreon's consent
    page, carrying a state only this account's callback will accept."""
    if not patreon.configured():
        raise HTTPException(503, "Patreon is not set up on this server")
    return {"url": patreon.authorize_url(patreon.make_state(ident.user_id), _redirect_uri(request))}


@router.get(CALLBACK_PATH, response_class=RedirectResponse)
async def patreon_callback(request: Request, svc: Svc, code: str = "", state: str = "") -> RedirectResponse:
    """Patreon sends the browser back here. Every outcome is a redirect to
    the Account sheet, which says what happened (`#account?patreon=…`)."""

    def back(outcome: str) -> RedirectResponse:
        return RedirectResponse(f"/#account?patreon={outcome}", status_code=302)

    ident = identity_or_none(svc, request.cookies, request.headers)
    if not patreon.configured() or ident is None or not code or patreon.read_state(state) != ident.user_id:
        return back("error")
    try:
        await asyncio.to_thread(patreon.link, svc.users, ident.user_id, code, _redirect_uri(request))
    except patreon.AlreadyLinked:
        return back("taken")
    except (patreon.Unlinked, httpx.HTTPError, ValueError, KeyError) as exc:
        log_event(logger, "patreon.link_failed", logging.WARNING, user=ident.user_id, error=str(exc)[:200])
        return back("error")
    return back("linked")


@router.post("/api/patreon/unlink")
async def patreon_unlink(ident: Ident, svc: Svc) -> S.Ok:
    """Forget the link, and with it the plan the pledge was worth. The pledge
    itself is Patreon's to cancel."""
    await asyncio.to_thread(svc.users.set_patreon, ident.user_id, None)
    log_event(logger, "patreon.unlinked", user=ident.user_id)
    return {"ok": True}


@router.post("/api/patreon/webhook")
async def patreon_webhook(request: Request, svc: Svc) -> S.Ok:
    """Patreon's `members:*` events (public: the signature is the sign-in).
    A pledge change for a linked account lands at once; one for a patron who
    has not linked is acknowledged and dropped."""
    body = await request.body()
    if not patreon.verify_signature(body, request.headers.get("x-patreon-signature") or ""):
        raise HTTPException(401, "bad signature")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400, "not JSON") from None
    event = request.headers.get("x-patreon-event") or ""
    if event.startswith("members:"):
        await asyncio.to_thread(patreon.apply_webhook, svc.users, event, payload)
    return {"ok": True}
