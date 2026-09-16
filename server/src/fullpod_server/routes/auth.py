"""Sign-in and the account: magic links, passwords, personal access tokens,
`/api/me` (docs/soft-launch-auth.md)."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from fullpod_server.auth import PASSWORD_MIN, SESSION_COOKIE, SESSION_DAYS, check_password, make_cookie, user_budgets
from fullpod_server.deps import Ident, Svc, identity_or_none, llm_allowed, public_url, set_cookie
from fullpod_server.features import llm_enabled
from fullpod_server.models import EmailIn, PasswordSet, PasswordSignIn, Rename, TokenCreate
from fullpod_server.oplog import log_event
from fullpod_server.usage import ledger

logger = logging.getLogger("fullpod_server.app")
router = APIRouter()


@router.get("/api/me")
async def me(request: Request, svc: Svc) -> Response:
    ident = identity_or_none(svc, request.cookies, request.headers)
    if ident is None:
        raise HTTPException(401, "sign in required")
    daily, monthly = user_budgets()
    spend = (
        await asyncio.to_thread(ledger().user_summary, ident.user_id)
        if llm_enabled()
        else {"today_usd": 0.0, "month_usd": 0.0}
    )
    return JSONResponse(
        {
            "user_id": ident.user_id,
            "name": ident.name,
            "role": ident.role,
            "email": ident.email,
            "budget": None if ident.is_owner else {"daily_usd": daily, "monthly_usd": monthly, **spend},
            "plan": "owner" if ident.is_owner else ident.plan,
            "llm_allowed": llm_allowed(ident),
            "has_password": bool((svc.users.get(ident.user_id) or {}).get("password")),
        }
    )


@router.post("/api/me")
async def rename_me(body: Rename, ident: Ident, svc: Svc) -> JSONResponse:
    user = svc.users.rename(ident.user_id, body.name)
    return JSONResponse({"name": (user or {}).get("name", "")})


@router.post("/api/auth/request")
async def auth_request(body: EmailIn, request: Request, svc: Svc) -> JSONResponse:
    ip = request.client.host if request.client else "?"
    if svc.flags.enabled("open_signin"):
        user = await asyncio.to_thread(svc.links.open_signin, body.email, ip, svc.allowlist, svc.users)
        if user is None:
            raise HTTPException(400, "enter a valid email")
        resp = JSONResponse({"ok": True, "signed_in": True})
        set_cookie(resp, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
        return resp
    return JSONResponse(await asyncio.to_thread(svc.links.request, body.email, ip, public_url(request), svc.allowlist))


@router.get("/auth/verify")
async def auth_verify(token: str, request: Request, svc: Svc) -> Response:
    doc = svc.links.verify_full(token)
    if not doc:
        return RedirectResponse("/#login?error=expired", status_code=302)
    user = svc.users.upsert_by_email(doc["email"])
    nxt = str(doc.get("next") or "")
    # An invite lands on its table; anything else on the lobby. Only a hash.
    resp = RedirectResponse("/" + (nxt if nxt.startswith("#") and len(nxt) < 80 else ""), status_code=302)
    set_cookie(resp, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
    return resp


@router.post("/api/auth/password")
async def auth_password(body: PasswordSignIn, request: Request, svc: Svc) -> Response:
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
    svc.users.touch(user["user_id"])
    resp = JSONResponse({"ok": True, "signed_in": True})
    set_cookie(resp, SESSION_COOKIE, make_cookie(user["user_id"]), request, SESSION_DAYS)
    return resp


@router.post("/api/me/password")
async def set_password(body: PasswordSet, ident: Ident, svc: Svc) -> JSONResponse:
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
    return JSONResponse({"ok": True, "has_password": bool(body.password)})


# ---- personal access tokens (headless clients) ----


@router.get("/api/auth/tokens")
async def list_tokens(ident: Ident, svc: Svc) -> JSONResponse:
    return JSONResponse({"tokens": await asyncio.to_thread(svc.tokens.list, ident.user_id)})


@router.post("/api/auth/tokens")
async def create_token(body: TokenCreate, ident: Ident, svc: Svc) -> JSONResponse:
    """Mint a token for scripts and CI: shown once, stored hashed. Sent as
    `Authorization: Bearer` it is this account wherever the cookie is."""
    raw, rec = await asyncio.to_thread(svc.tokens.create, ident.user_id, body.label)
    log_event(logger, "token.created", user=ident.user_id, token=rec["id"], label=rec["label"])
    return JSONResponse({"token": raw, **rec})


@router.delete("/api/auth/tokens/{token_id}")
async def revoke_token(token_id: str, ident: Ident, svc: Svc) -> JSONResponse:
    if not await asyncio.to_thread(svc.tokens.revoke, ident.user_id, token_id):
        raise HTTPException(404, "unknown token")
    log_event(logger, "token.revoked", user=ident.user_id, token=token_id)
    return JSONResponse({"ok": True})


@router.post("/api/auth/logout")
async def auth_logout() -> Response:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp
