"""Sign-in and the account: magic links, passwords, personal access tokens,
`/api/me` (docs/soft-launch-auth.md)."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from fullpod_server import patreon
from fullpod_server import shapes as S
from fullpod_server.auth import PASSWORD_MIN, SESSION_COOKIE, SESSION_DAYS, check_password, make_cookie, user_budgets
from fullpod_server.credits import credits
from fullpod_server.deps import Ident, Svc, identity_of, llm_allowed, public_url, request_user, set_cookie, shows_ads
from fullpod_server.features import llm_enabled
from fullpod_server.mats import normalize_prefs
from fullpod_server.models import (
    EmailIn,
    FlagSet,
    MatsSet,
    PasswordIn,
    PasswordSignIn,
    Rename,
    TokenArtSet,
    TokenCreate,
)
from fullpod_server.oplog import log_event
from fullpod_server.reports import report_emails
from fullpod_server.social import history_visibility
from fullpod_server.usage import ledger

logger = logging.getLogger("fullpod_server.app")
router = APIRouter()


@router.get("/api/me")
async def me(request: Request, svc: Svc) -> S.Me:
    user = request_user(request, svc)
    if user is None:
        raise HTTPException(401, "sign in required")
    ident = identity_of(user)
    daily, monthly = user_budgets()
    if user.get("patreon"):
        # A link last read over a day ago is read again (docs/patreon.md); the
        # plan the rest of this answer reports is the one that comes back.
        user = await asyncio.to_thread(patreon.recheck, svc.users, user)
        ident = identity_of(user)
    spend = (
        await asyncio.to_thread(ledger().user_summary, ident.user_id)
        if llm_enabled()
        else {"today_usd": 0.0, "month_usd": 0.0}
    )
    if llm_enabled() and user:
        await asyncio.to_thread(credits().ensure_grants, user)  # the standing grants, posted once (docs/credits.md)
    return {
        "user_id": ident.user_id,
        "name": ident.name,
        "role": ident.role,
        "email": ident.email,
        "budget": None if ident.is_owner else {"daily_usd": daily, "monthly_usd": monthly, **spend},
        "credits": await asyncio.to_thread(credits().view, ident.user_id) if llm_enabled() else None,
        "plan": "owner" if ident.is_owner else ident.plan,
        "llm_allowed": llm_allowed(ident),
        "ads": shows_ads(ident),
        "patreon": patreon.public_link(user),
        "has_password": bool(user.get("password")),
        "history_visibility": history_visibility(user),
        "report_emails": report_emails(user),
        "token_art": user.get("token_art") or {},
        "mats": normalize_prefs(user.get("mats")),
    }


@router.get("/api/me/credits")
async def my_credits(ident: Ident, svc: Svc) -> S.MyCredits:
    """Your balance and your own credits ledger, newest first (docs/credits.md):
    every grant, purchase and charge against this account."""
    user = svc.users.get(ident.user_id)
    if user:
        await asyncio.to_thread(credits().ensure_grants, user)
    entries = await asyncio.to_thread(credits().rows, ident.user_id)
    return {"credits": credits().view(ident.user_id), "entries": list(reversed(entries))[:200]}


@router.post("/api/me/report-emails")
async def set_my_report_emails(body: FlagSet, ident: Ident, svc: Svc) -> S.ReportEmails:
    """Whether closing one of your problem reports emails you what was done
    (`docs/app-health.md` "Reporter loop"). On by default; the Account sheet
    lists the notes either way."""
    user = svc.users.set_report_emails(ident.user_id, body.enabled)
    return {"report_emails": report_emails(user)}


@router.post("/api/me")
async def rename_me(body: Rename, ident: Ident, svc: Svc) -> S.Name:
    user = svc.users.rename(ident.user_id, body.name)
    return {"name": (user or {}).get("name", "")}


@router.post("/api/me/token-art")
async def set_my_token_art(body: TokenArtSet, ident: Ident, svc: Svc) -> S.TokenArtOverrides:
    """This account's standing pick for a token (`docs/decks.md "Token art"`); a
    deck's own override (`POST /api/decks/{id}/token-art`) wins over it."""
    choice = body.choice.model_dump() if body.choice else None
    user = await asyncio.to_thread(svc.users.set_token_art, ident.user_id, body.signature, choice)
    return {"token_art": (user or {}).get("token_art") or {}}


@router.post("/api/me/mats")
async def set_my_mats(body: MatsSet, ident: Ident, svc: Svc) -> S.Mats:
    """This account's playmats (`docs/board-ui.md "Playmats"`): the default,
    one per commander, and whether opponents see them. Replaces the record."""
    user = await asyncio.to_thread(svc.users.set_mats, ident.user_id, body.model_dump())
    return {"mats": normalize_prefs((user or {}).get("mats"))}


@router.post("/api/auth/request")
async def auth_request(body: EmailIn, request: Request, response: Response, svc: Svc) -> S.LinkRequest:
    ip = request.client.host if request.client else "?"
    if svc.flags.enabled("open_signin"):
        user = await asyncio.to_thread(svc.links.open_signin, body.email, ip, svc.allowlist, svc.users)
        if user is None:
            raise HTTPException(400, "enter a valid email")
        set_cookie(response, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
        return {"ok": True, "signed_in": True}
    return await asyncio.to_thread(
        svc.links.request,
        body.email,
        ip,
        public_url(request),
        svc.allowlist,
        open_signup=svc.flags.enabled("open_signup"),
    )


@router.get("/auth/verify", response_class=RedirectResponse)
async def auth_verify(token: str, request: Request, svc: Svc) -> Response:
    doc = svc.links.verify_full(token)
    if not doc:
        return RedirectResponse("/#login?error=expired", status_code=302)
    # An open sign-up proved the address: it joins the allowlist so its next
    # link still comes once the flag is off again.
    if svc.flags.enabled("open_signup") and not svc.allowlist.allows(doc["email"]):
        svc.allowlist.add(doc["email"])
    user = svc.users.upsert_by_email(doc["email"])
    nxt = str(doc.get("next") or "")
    # An invite lands on its table; anything else on the lobby. Only a hash.
    resp = RedirectResponse("/" + (nxt if nxt.startswith("#") and len(nxt) < 80 else ""), status_code=302)
    set_cookie(resp, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
    return resp


@router.post("/api/auth/password")
async def auth_password(body: PasswordSignIn, request: Request, response: Response, svc: Svc) -> S.Ok:
    """Password sign-in — additive to magic links (which remain the
    account-creation and forgot-password path). Uniform 401 whether the
    email is unknown or the password wrong; rate-limited like links."""
    ip = request.client.host if request.client else "?"
    email = body.email.strip().lower()
    if svc.links.limited(f"pw:{email}", 10, 15 * 60) or svc.links.limited(f"pwip:{ip}", 30, 3600):
        raise HTTPException(429, "too many attempts — wait a bit or use a sign-in link")
    user = await asyncio.to_thread(svc.users.by_email, email)
    if user is None or not await asyncio.to_thread(check_password, body.password, user.get("password")):
        raise HTTPException(401, "wrong email or password")
    svc.users.touch(user)
    set_cookie(response, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
    return {"ok": True, "signed_in": True}


@router.post("/api/me/password")
async def set_password(body: PasswordIn, ident: Ident, svc: Svc) -> S.PasswordSet:
    """Set, change, or clear ("") the signed-in user's password. Changing
    or clearing an existing one requires `current` (a session cookie alone
    shouldn't be enough to lock the account's owner out). Forgot it? A
    magic link signs in without it; then set a new one here."""
    existing = (svc.users.get(ident.user_id) or {}).get("password")
    if existing and not check_password(body.current, existing):
        raise HTTPException(403, "current password is wrong")
    if body.password and len(body.password) < PASSWORD_MIN:
        raise HTTPException(400, f"password must be at least {PASSWORD_MIN} characters")
    svc.users.set_password(ident.user_id, body.password or None)
    return {"ok": True, "has_password": bool(body.password)}


# ---- personal access tokens (headless clients) ----


@router.get("/api/auth/tokens")
async def list_tokens(ident: Ident, svc: Svc) -> S.AccessTokens:
    return {"tokens": await asyncio.to_thread(svc.tokens.list, ident.user_id)}


@router.post("/api/auth/tokens")
async def create_token(body: TokenCreate, ident: Ident, svc: Svc) -> S.AccessTokenCreated:
    """Mint a token for scripts and CI: shown once, stored hashed. Sent as
    `Authorization: Bearer` it is this account wherever the cookie is."""
    raw, rec = await asyncio.to_thread(svc.tokens.create, ident.user_id, body.label)
    log_event(logger, "token.created", user=ident.user_id, token=rec["id"], label=rec["label"])
    return {"token": raw, **rec}


@router.delete("/api/auth/tokens/{token_id}")
async def revoke_token(token_id: str, ident: Ident, svc: Svc) -> S.Ok:
    if not await asyncio.to_thread(svc.tokens.revoke, ident.user_id, token_id):
        raise HTTPException(404, "unknown token")
    log_event(logger, "token.revoked", user=ident.user_id, token=token_id)
    return {"ok": True}


@router.post("/api/auth/logout")
async def auth_logout(response: Response) -> S.Ok:
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}
