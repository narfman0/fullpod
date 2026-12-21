"""Request-scoped dependencies and guards shared by every router: the
services bundle, who is asking (cookie or bearer token), owner-only, the
LLM/plan gate and the budget check, and two small response helpers."""

from __future__ import annotations

import ipaddress
import logging
import os
from collections.abc import Mapping
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from starlette.websockets import WebSocket

from fullpod_server.auth import SESSION_COOKIE, Identity, UserStore, effective_plan, read_cookie, user_budgets
from fullpod_server.credits import credits, estimate_usd
from fullpod_server.features import llm_enabled
from fullpod_server.flags import FlagStore
from fullpod_server.oplog import log_event
from fullpod_server.services import Services
from fullpod_server.usage import ledger

logger = logging.getLogger("fullpod_server.app")


def services(request: Request) -> Services:
    return request.app.state.services


def ws_services(ws: WebSocket) -> Services:
    return ws.app.state.services


def user_or_none(svc: Services, cookies: Mapping[str, str], headers: Mapping[str, str] | None = None) -> dict | None:
    """The signed-in person's row, else None. A personal access token
    (`Authorization: Bearer fp_…`, docs/soft-launch-auth.md) is the user
    exactly as the cookie would be; it wins when both are present and a bad
    one never falls back. One read of the row (a store round trip on
    Postgres); `touch` reuses it."""
    auth = (headers or {}).get("authorization") or ""
    if auth.lower().startswith("bearer "):
        user_id = svc.tokens.resolve(auth[7:].strip())
        if user_id is None:
            return None
    else:
        user_id = read_cookie(cookies.get(SESSION_COOKIE))
    user = svc.users.get(user_id) if user_id else None
    if user is not None:
        svc.users.touch(user)
    return user


def identity_of(user: dict) -> Identity:
    return Identity(
        user_id=user["user_id"],
        name=user.get("name") or "",
        role=user.get("role", "friend"),
        email=user.get("email", ""),
        plan=effective_plan(user),
    )


def identity_or_none(
    svc: Services, cookies: Mapping[str, str], headers: Mapping[str, str] | None = None
) -> Identity | None:
    """None = not signed in; for the websockets and public paths the session
    middleware does not guard. An HTTP route under it takes `Ident`."""
    user = user_or_none(svc, cookies, headers)
    return identity_of(user) if user is not None else None


def request_user(request: Request, svc: Services) -> dict | None:
    """The row the session middleware (app.py) already read for this request,
    so a guarded route never reads it again; resolved here otherwise."""
    user = getattr(request.state, "user", None)
    return user if user is not None else user_or_none(svc, request.cookies, request.headers)


def identity(request: Request, svc: Services = Depends(services)) -> Identity:
    user = request_user(request, svc)
    if user is None:
        raise HTTPException(401, "sign in required")
    return identity_of(user)


def owner_only(ident: Identity = Depends(identity)) -> Identity:
    if not ident.is_owner:
        raise HTTPException(403, "owner only")
    return ident


Svc = Annotated[Services, Depends(services)]
Ident = Annotated[Identity, Depends(identity)]
Owner = Annotated[Identity, Depends(owner_only)]


# ---- gates ----


def _owner_only_now(ident: Identity) -> bool:
    """The `llm_owner_only` flag: LLM features held back from everyone but the owner and the testers."""
    return not ident.is_tester and FlagStore().enabled("llm_owner_only")


def _has_llm_access(ident: Identity) -> bool:
    """Credit, not the plan, is what unlocks LLM features (docs/plans.md): a
    paid plan has them (and 402s when its balance runs out), and a free
    account has them for as long as it holds any credit — a signup grant, a
    top-up from the owner. The standing grants are posted first, so a new
    account's signup credit counts on its first request."""
    if ident.llm_plan:
        return True
    user = UserStore().get(ident.user_id)
    if user is None:
        return False
    credits().ensure_grants(user)
    return credits().balance_usd(ident.user_id) > 0


def llm_visible(ident: Identity) -> bool:
    """Whether this account is shown LLM features at all. With `llm_owner_only`
    on, everyone but the owner and the testers sees none of them — no locked
    seat, no Generate, no review, no credit — so they don't know they exist
    (owner decision, 2026-12-10). Visible but not allowed is the locked,
    upsell view a free account without credit gets when the switch is off."""
    return llm_enabled() and not _owner_only_now(ident)


def llm_allowed(ident: Identity) -> bool:
    """LLM opponents/generation/review for this account: the server switch, a plan or a balance, and the owner-only flag."""
    return llm_enabled() and not _owner_only_now(ident) and _has_llm_access(ident)


def shows_ads(ident: Identity) -> bool:
    """Whether this account sees the ad slots (docs/plans.md "Ads"): the
    `ads` flag is on and the account is on the free plan. No ad network is
    wired — the slots carry the house ad — so this is the seam, not the ads."""
    return ident.plan == "free" and not ident.is_owner and FlagStore().enabled("ads")


def require_llm(ident: Identity) -> None:
    if not llm_enabled():
        raise HTTPException(503, "LLM opponents are disabled on this server (no LLM provider key)")
    if not _has_llm_access(ident):
        raise HTTPException(403, "LLM opponents need credit or a paid plan — see Plans on your account")
    if _owner_only_now(ident):
        raise HTTPException(403, "LLM features are switched off for everyone but the host right now")


def resolve_cpu(ident: Identity, requested: bool | None) -> bool:
    """The one rule for what pilots an AI seat. Asked for a CPU seat: CPU.
    Asked for an LLM seat (`requested` False): allowed only with the server
    key and the account's plan, else refused with the reason. Not specified:
    an LLM pilot when this account may have one, else XMage's CPU."""
    if requested is None:
        return not llm_allowed(ident)
    if not requested:
        require_llm(ident)
    return bool(requested)


def require_not_maintenance(svc: Services) -> None:
    if svc.maintenance():
        raise HTTPException(503, "Full Pod is in maintenance mode — back soon")


def check_budget(
    svc: Services, ident: Identity | None = None, kind: str = "game", units: int = 1, plans: int = 0
) -> None:
    """Refuse LLM spend the box or the account cannot afford (402), before it
    starts and never mid-game. In order: the box's own daily cap (our money,
    always first), then this account's balance minus what its running work
    already holds (docs/credits.md), then the per-user caps as the safety net
    over the balance. `kind` is what is about to be paid for — a game, a
    review — and prices the check; `units` is how many of it (a game is priced
    per LLM seat), `plans` how many gameplans a game generates first."""
    require_not_maintenance(svc)
    if not llm_enabled():
        return  # nothing can spend
    summary = ledger().budget()  # one rollup read, never the whole ledger (#132)
    if summary["over_budget"]:
        log_event(logger, "budget.refused", logging.WARNING, scope="global", user=ident.user_id if ident else None)
        raise HTTPException(
            402,
            f"Daily budget reached (${summary['today_usd']:.2f} of ${summary['daily_budget_usd']:.2f}); "
            "running games finish, new games and generation wait until tomorrow.",
        )
    if ident is not None and not ident.is_owner:
        check_credit(svc, ident, kind, units, plans)
        daily, monthly = user_budgets()
        mine = ledger().user_summary(ident.user_id)
        if daily is not None and mine["today_usd"] >= daily:
            log_event(logger, "budget.refused", logging.WARNING, scope="user_daily", user=ident.user_id)
            raise HTTPException(
                402,
                f"Your daily budget is used up (${mine['today_usd']:.2f} of ${daily:.2f}); free XMage-AI games still work.",
            )
        if monthly is not None and mine["month_usd"] >= monthly:
            log_event(logger, "budget.refused", logging.WARNING, scope="user_monthly", user=ident.user_id)
            raise HTTPException(
                402,
                f"Your monthly budget is used up (${mine['month_usd']:.2f} of ${monthly:.2f}); free XMage-AI games still work.",
            )


def check_credit(svc: Services, ident: Identity, kind: str = "game", units: int = 1, plans: int = 0) -> None:
    """The balance gate (docs/credits.md): the standing grants are posted
    first, then what is left after the reservations on this account's running
    work must cover one more `kind`."""
    user = svc.users.get(ident.user_id)
    if user is not None:
        credits().ensure_grants(user)
    need = estimate_usd(kind, units, plans)
    have = credits().available_usd(ident.user_id)
    if have >= need:
        return
    log_event(logger, "budget.refused", logging.WARNING, scope="credit", user=ident.user_id, kind=kind)
    raise HTTPException(
        402,
        f"Not enough credit: this costs about ${need:.2f} and you have ${max(have, 0):.2f} left. "
        "See Plans on your account, or ask the host to top you up; free XMage-AI games still work.",
    )


# ---- response helpers ----


def client_ip(request: Request) -> str:
    """The address a request came from, for the sign-in rate limits. On Fly
    (`FLY_APP_NAME` is set in every Machine) the socket peer is Fly's proxy,
    which puts the real client in `Fly-Client-IP`; anywhere else (the LAN
    mirror, `make server`) that header is the client's own word and is
    ignored, and the socket peer is the client (docs/soft-launch-auth.md).
    An IPv6 address is its /64: one line or VPS holds the whole prefix, so
    keying the address would hand out 2**64 buckets (#121)."""
    raw = ""
    if os.environ.get("FLY_APP_NAME"):
        raw = request.headers.get("fly-client-ip", "").strip()
    if not raw:
        raw = request.client.host if request.client else "?"
    return rate_key_ip(raw)


def rate_key_ip(raw: str) -> str:
    """`raw` as the rate limits key it: IPv4 as is, IPv6 as its /64 (an
    IPv4-mapped one as the IPv4), anything unparseable cut to 64 chars."""
    try:
        addr = ipaddress.ip_address(raw.split("%", 1)[0])
    except ValueError:
        return raw[:64]
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, 64), strict=False))
    return str(addr)


def public_url(request: Request) -> str:
    return (
        os.environ.get("FULLPOD_PUBLIC_URL")
        or f"{request.url.scheme}://{request.headers.get('host', request.url.netloc)}"
    )


def set_cookie(resp: Response, name: str, value: str, request: Request, days: int) -> None:
    """`Secure` whenever the box is served over https: the request's own
    scheme says `http` behind a proxy that ends TLS (Fly's), so the public
    URL's scheme counts too, and a cookie set there never travels in clear."""
    secure = request.url.scheme == "https" or os.environ.get("FULLPOD_PUBLIC_URL", "").strip().lower().startswith(
        "https://"
    )
    resp.set_cookie(
        name,
        value,
        max_age=days * 86400,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
