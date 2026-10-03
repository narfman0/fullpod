"""Patreon as the subscription (docs/patreon.md): an account links its
Patreon identity, and what it pledges there is its plan here. Patreon does
the billing, the failed cards, the cancellations and the tax; this module
only reads a membership and turns it into `supporter` or `pro`.

Three ways the plan stays true, none of them scheduled:

- **Linking** (OAuth, scope `identity`): the callback reads the member's
  pledge to our campaign once and stores it on the user record.
- **The webhook** (`members:*`): Patreon posts every pledge change, signed;
  a change for a linked account lands at once.
- **The re-check**: a link older than `RECHECK_SECONDS` is read again the next
  time its account asks for `/api/me`, with the refresh token kept from the
  link — what catches a webhook that never arrived.

A pledge is worth a plan by its amount (`plan_for`), not by a tier id: the
two thresholds are the whole configuration, and a tier renamed or re-made on
Patreon changes nothing here. Nothing in here runs without
`FULLPOD_PATREON_CLIENT_ID` / `_SECRET` (`configured`).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from urllib.parse import urlencode

import httpx

from fullpod_server.auth import UserStore, sign
from fullpod_server.oplog import log_event

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://www.patreon.com/oauth2/authorize"
TOKEN_URL = "https://www.patreon.com/api/oauth2/token"
IDENTITY_URL = "https://www.patreon.com/api/oauth2/v2/identity"
STATE_MINUTES = 15
RECHECK_SECONDS = 24 * 3600
TIMEOUT = 10.0


class Unlinked(Exception):
    """Patreon no longer honours the link (the grant was revoked there)."""


def _env(var: str) -> str:
    return os.environ.get(var, "").strip()


def configured() -> bool:
    return bool(_env("FULLPOD_PATREON_CLIENT_ID") and _env("FULLPOD_PATREON_CLIENT_SECRET"))


def page_url() -> str:
    """Where a player goes to pledge: the campaign page."""
    return _env("FULLPOD_PATREON_URL")


def threshold_cents(plan: str) -> int:
    """The smallest monthly pledge, in cents, that is worth `plan`."""
    if plan == "pro":
        return int(_env("FULLPOD_PATREON_PRO_CENTS") or 1000)
    return int(_env("FULLPOD_PATREON_SUPPORTER_CENTS") or 400)


def plan_for(status: str | None, cents: int) -> str:
    """What a pledge is worth here. Only an active patron's entitlement
    counts: a declined or former one is the free plan until Patreon says
    otherwise."""
    if status != "active_patron":
        return "free"
    if cents >= threshold_cents("pro"):
        return "pro"
    if cents >= threshold_cents("supporter"):
        return "supporter"
    return "free"


# ---- the OAuth round trip ----


def make_state(user_id: str, now: float | None = None) -> str:
    """Signed, short-lived, and bound to the account that asked: the callback
    refuses a state that is not the signed-in account's own."""
    exp = int((now or time.time()) + STATE_MINUTES * 60)
    return f"{user_id}.{exp}.{sign(f'patreon.{user_id}.{exp}')}"


def read_state(state: str, now: float | None = None) -> str | None:
    """The user id a state was made for, or None if forged or expired."""
    if state.count(".") != 2:
        return None
    user_id, exp, sig = state.split(".")
    if not exp.isdigit() or not hmac.compare_digest(sig, sign(f"patreon.{user_id}.{exp}")):
        return None
    return user_id if int(exp) >= (now or time.time()) else None


def authorize_url(state: str, redirect_uri: str) -> str:
    return (
        AUTHORIZE_URL
        + "?"
        + urlencode(
            {
                "response_type": "code",
                "client_id": _env("FULLPOD_PATREON_CLIENT_ID"),
                "redirect_uri": redirect_uri,
                "scope": "identity",  # without identity.memberships: our campaign's membership only
                "state": state,
            }
        )
    )


def _token(form: dict) -> dict:
    form = {
        **form,
        "client_id": _env("FULLPOD_PATREON_CLIENT_ID"),
        "client_secret": _env("FULLPOD_PATREON_CLIENT_SECRET"),
    }
    r = httpx.post(TOKEN_URL, data=form, timeout=TIMEOUT)
    if r.status_code in (400, 401):
        raise Unlinked(r.text[:200])
    r.raise_for_status()
    return r.json()


def exchange(code: str, redirect_uri: str) -> dict:
    """The single-use code for tokens: `{access_token, refresh_token, …}`."""
    return _token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri})


def refresh(refresh_token: str) -> dict:
    return _token({"grant_type": "refresh_token", "refresh_token": refresh_token})


def membership(access_token: str) -> dict:
    """Who this is on Patreon and what they pledge to our campaign:
    `{id, name, status, cents}`; no membership is `status` None, 0 cents."""
    r = httpx.get(
        IDENTITY_URL,
        params={
            "include": "memberships",
            "fields[user]": "full_name",
            "fields[member]": "patron_status,currently_entitled_amount_cents",
        },
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=TIMEOUT,
    )
    if r.status_code == 401:
        raise Unlinked(r.text[:200])
    r.raise_for_status()
    return parse_identity(r.json())


def parse_identity(doc: dict) -> dict:
    data = doc.get("data") or {}
    members = [m.get("attributes") or {} for m in doc.get("included") or [] if m.get("type") == "member"]
    # Scope `identity` returns at most our own campaign's membership; if there
    # were ever several, the one worth the most is the one that counts.
    best = max(members, key=lambda m: plan_rank(m), default={})
    return {
        "id": str(data.get("id") or ""),
        "name": (data.get("attributes") or {}).get("full_name") or "",
        "status": best.get("patron_status"),
        "cents": int(best.get("currently_entitled_amount_cents") or 0),
    }


def plan_rank(member: dict) -> tuple[bool, int]:
    return (member.get("patron_status") == "active_patron", int(member.get("currently_entitled_amount_cents") or 0))


# ---- the link on the user record ----


def link_doc(member: dict, refresh_token: str | None, *, linked: float | None = None) -> dict:
    now = time.time()
    return {
        "id": member["id"],
        "name": member.get("name") or "",
        "status": member.get("status"),
        "cents": member.get("cents") or 0,
        "plan": plan_for(member.get("status"), member.get("cents") or 0),
        "linked": linked or now,
        "checked": now,
        "refresh_token": refresh_token,
    }


def public_link(user: dict) -> dict | None:
    """The link as the account (and the owner's People table) may see it —
    never the refresh token."""
    link = user.get("patreon")
    if not link:
        return None
    return {k: link.get(k) for k in ("name", "status", "cents", "plan", "linked", "checked")}


class AlreadyLinked(Exception):
    """That Patreon account is linked to a different account here."""


def link(users: UserStore, user_id: str, code: str, redirect_uri: str) -> dict:
    """Finish the OAuth round trip for `user_id`: read the membership, store
    the link. One Patreon account is one account here — a pledge is not
    shared by linking it twice."""
    tokens = exchange(code, redirect_uri)
    member = membership(tokens["access_token"])
    if not member["id"]:
        raise Unlinked("Patreon returned no identity")
    other = users.by_patreon_id(member["id"])
    if other is not None and other["user_id"] != user_id:
        raise AlreadyLinked(member["id"])
    doc = link_doc(member, tokens.get("refresh_token"))
    users.set_patreon(user_id, doc)
    log_event(logger, "patreon.linked", user=user_id, plan=doc["plan"], status=doc["status"], cents=doc["cents"])
    return doc


def recheck(users: UserStore, user: dict, now: float | None = None) -> dict:
    """Read a stale link again (see the module docstring); returns the user
    record as it stands afterwards. Patreon being down changes nothing — the
    plan is kept and the next request tries again; Patreon refusing the
    grant drops the pledge's plan, the link itself staying so the Account
    sheet can say to link again."""
    link_ = user.get("patreon")
    if not link_ or not configured() or (now or time.time()) - float(link_.get("checked") or 0) < RECHECK_SECONDS:
        return user
    try:
        if not link_.get("refresh_token"):
            raise Unlinked("no refresh token")
        tokens = refresh(link_["refresh_token"])
        member = membership(tokens["access_token"])
        doc = link_doc(member, tokens.get("refresh_token") or link_["refresh_token"], linked=link_.get("linked"))
        doc["id"] = link_["id"]  # the link is to this Patreon account, whatever the read says
    except Unlinked:
        doc = {**link_, "status": "unlinked", "cents": 0, "plan": "free", "checked": time.time(), "refresh_token": None}
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        log_event(logger, "patreon.recheck_failed", logging.WARNING, user=user["user_id"], error=str(exc)[:200])
        return user
    if doc["plan"] != link_.get("plan"):
        log_event(logger, "patreon.plan_changed", user=user["user_id"], plan=doc["plan"], was=link_.get("plan"))
    return users.set_patreon(user["user_id"], doc) or user


# ---- the webhook ----


def verify_signature(body: bytes, signature: str) -> bool:
    """`X-Patreon-Signature` is the hex HMAC-MD5 of the body under the
    webhook's secret (Patreon's choice of digest, not ours)."""
    secret = _env("FULLPOD_PATREON_WEBHOOK_SECRET")
    if not secret or not signature:
        return False
    want = hmac.new(secret.encode(), body, hashlib.md5).hexdigest()
    return hmac.compare_digest(want, signature.strip().lower())


def apply_webhook(users: UserStore, event: str, payload: dict) -> dict | None:
    """One `members:*` event: the member's new state onto the linked account,
    if there is one. Returns the updated user, or None when the patron has
    not linked an account here (linking later reads the pledge itself)."""
    data = payload.get("data") or {}
    attrs = data.get("attributes") or {}
    patreon_id = str((((data.get("relationships") or {}).get("user") or {}).get("data") or {}).get("id") or "")
    user = users.by_patreon_id(patreon_id) if patreon_id else None
    if user is None:
        return None
    gone = event.endswith(":delete")
    link_ = user["patreon"]
    status = "former_patron" if gone else attrs.get("patron_status")
    cents = 0 if gone else int(attrs.get("currently_entitled_amount_cents") or 0)
    doc = {**link_, "status": status, "cents": cents, "plan": plan_for(status, cents), "checked": time.time()}
    log_event(
        logger, "patreon.webhook", user=user["user_id"], patreon_event=event, plan=doc["plan"], was=link_.get("plan")
    )
    return users.set_patreon(user["user_id"], doc)
