"""Accounts, sessions, magic links, allowlist (design: docs/soft-launch-auth.md).

Always on: `/api/*` and the game websocket need a signed `fp_session` cookie,
minted by a magic link (`POST /api/auth/request` → `GET /auth/verify`) or
directly when the `open_signin` feature flag is on (flags.py — owner-toggled
from the Admin page). `FULLPOD_OWNER_EMAIL` names the owner and is required
to start.

Everything is stdlib: HMAC-SHA256 signatures with `FULLPOD_SECRET` (generated
into `$FULLPOD_HOME/secret` when unset and the store is SQLite; required to
start when `FULLPOD_DB_URL` is a network store), tokens stored hashed in the document
store, senders `paste` (link goes to the log + the owner's admin page) or
`resend` (used whenever `RESEND_API_KEY` is set).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from fullpod_server.mats import normalize_prefs
from fullpod_server.paths import home
from fullpod_server.storage import DocumentStore, default_db_url, default_store

logger = logging.getLogger(__name__)

USERS = "users"
AUTH = "auth"  # docs: allowlist, tokens, pending
REQUESTS_LOG = "access_requests"
SESSION_COOKIE = "fp_session"
SESSION_DAYS = 90
TOKEN_MINUTES = 15
OWNER_ID = "owner"


def owner_email() -> str:
    return os.environ.get("FULLPOD_OWNER_EMAIL", "").strip().lower()


PLANS = ("free", "supporter", "pro")  # lowest first: the order is what "the higher plan" means


def effective_plan(user: dict) -> str:
    """The plan an account actually has: the higher of what the owner set by
    hand and what its linked Patreon pledge is worth (docs/patreon.md), so a
    lapsed pledge never takes away a plan the owner gave. The owner is pro."""
    if user.get("role") == "owner":
        return "pro"
    held = [p for p in (user.get("plan"), (user.get("patreon") or {}).get("plan")) if p in PLANS]
    return max(held, key=PLANS.index, default="free")


ROLES = ("friend", "tester")  # what the owner can make an account; "owner" is FULLPOD_OWNER_EMAIL's alone


@dataclass(frozen=True)
class Identity:
    user_id: str
    name: str
    role: str  # owner | friend | tester
    email: str = ""
    plan: str = "pro"  # free | supporter | pro (docs/plans.md): what the monthly credit and the ads follow

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"

    @property
    def is_tester(self) -> bool:
        """On the owner's side of the `llm_owner_only` switch: keeps LLM features while everyone else is locked out."""
        return self.role in ("owner", "tester")

    @property
    def llm_plan(self) -> bool:
        """Whether this account's plan includes LLM features (server switch
        aside). A free account has them too while it holds credit — that is
        the balance's question, asked in `deps.llm_allowed`."""
        return self.is_owner or self.plan != "free"


# ---------- signing ----------

_SECRET: bytes | None = None
_SECRET_LOCK = threading.Lock()


def secret() -> bytes:
    """The HMAC key: `FULLPOD_SECRET`, or a key generated into
    `$FULLPOD_HOME/secret` — but only while the document store is a SQLite
    file on this machine too. With a network store (`FULLPOD_DB_URL` not
    `sqlite:///`) the accounts outlive any one machine's disk, so a generated
    key would sign everyone out on a restore or a second machine; that box
    refuses instead (docs/soft-launch-auth.md "Identity model")."""
    global _SECRET
    if _SECRET is not None:
        return _SECRET
    with _SECRET_LOCK:
        if _SECRET is None:
            env = os.environ.get("FULLPOD_SECRET")
            if env:
                _SECRET = env.encode()
            elif not default_db_url().startswith("sqlite:///"):
                raise RuntimeError(
                    "FULLPOD_SECRET is required when FULLPOD_DB_URL is a network store: the accounts live "
                    "in that shared database, and a key generated onto this machine's disk would sign "
                    "everyone out on a restore or a second machine (set it as a provider secret)"
                )
            else:
                path = home() / "secret"
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(secrets.token_urlsafe(48))
                    path.chmod(0o600)
                _SECRET = path.read_text().strip().encode()
    return _SECRET


def reset_secret_cache() -> None:
    global _SECRET
    _SECRET = None


def sign(payload: str) -> str:
    return hmac.new(secret(), payload.encode(), hashlib.sha256).hexdigest()[:32]


def make_cookie(user_id: str, days: int = SESSION_DAYS, now: float | None = None) -> str:
    exp = int((now or time.time()) + days * 86400)
    payload = f"{user_id}.{exp}"
    return f"{payload}.{sign(payload)}"


def read_cookie(value: str | None, now: float | None = None) -> str | None:
    """user_id from a session cookie, or None if missing/forged/expired."""
    if not value or value.count(".") != 2:
        return None
    user_id, exp, sig = value.split(".")
    if not hmac.compare_digest(sig, sign(f"{user_id}.{exp}")):
        return None
    if int(exp) < (now or time.time()):
        return None
    return user_id


# ---------- users ----------


class UserStore:
    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()

    def get(self, user_id: str) -> dict | None:
        return self.store.get(USERS, user_id)

    def by_email(self, email: str) -> dict | None:
        email = email.strip().lower()
        return next(iter(self.store.list(USERS, where={"email": email})), None)

    def list(self) -> list[dict]:
        return sorted(self.store.list(USERS), key=lambda u: u.get("created") or 0)

    def upsert_by_email(self, email: str, *, role: str | None = None) -> dict:
        email = email.strip().lower()
        user = self.by_email(email)
        if user is None:
            user = {
                "user_id": OWNER_ID if email and email == owner_email() else secrets.token_hex(6),
                "email": email,
                "name": email.split("@")[0][:24],
                "role": role or ("owner" if email == owner_email() else "friend"),
                "plan": "pro" if email == owner_email() else "free",  # everyone starts free; the owner upgrades
                "created": time.time(),
            }
        user["last_seen"] = time.time()
        if role:
            user["role"] = role
        self.store.put(USERS, user["user_id"], user)
        return user

    def ensure_owner(self) -> dict:
        """The owner's row, keyed by FULLPOD_OWNER_EMAIL."""
        user = self.get(OWNER_ID)
        if user is None:
            user = {"user_id": OWNER_ID, "email": owner_email(), "name": "", "role": "owner", "created": time.time()}
            self.store.put(USERS, OWNER_ID, user)
        elif owner_email() and user.get("email") != owner_email():
            user["email"] = owner_email()
            self.store.put(USERS, OWNER_ID, user)
        return user

    def set_plan(self, user_id: str, plan: str) -> dict | None:
        assert plan in PLANS, f"plan must be one of {PLANS}"
        user = self.get(user_id)
        if user is None:
            return None
        user["plan"] = plan
        self.store.put(USERS, user_id, user)
        return user

    def by_patreon_id(self, patreon_id: str) -> dict | None:
        return next(iter(self.store.list(USERS, where={"patreon.id": patreon_id})), None)

    def set_patreon(self, user_id: str, link: dict | None) -> dict | None:
        """The account's Patreon link (docs/patreon.md): who it is there, what
        the pledge is worth as a plan, and the refresh token the daily
        re-check uses. None unlinks."""
        user = self.get(user_id)
        if user is None:
            return None
        if link is None:
            user.pop("patreon", None)
        else:
            user["patreon"] = link
        self.store.put(USERS, user_id, user)
        return user

    def set_credits(self, user_id: str, balance_usd: float) -> dict | None:
        """The cached credit balance (docs/credits.md): the credits ledger is
        the truth, this is the sum it recomputed after its last row."""
        user = self.get(user_id)
        if user is None:
            return None
        user["credits"] = round(float(balance_usd), 6)
        self.store.put(USERS, user_id, user)
        return user

    def set_role(self, user_id: str, role: str) -> dict | None:
        """friend <-> tester; the owner's row is never changed (it is FULLPOD_OWNER_EMAIL's)."""
        assert role in ROLES, f"role must be one of {ROLES}"
        user = self.get(user_id)
        if user is None or user.get("role") == "owner":
            return None
        user["role"] = role
        self.store.put(USERS, user_id, user)
        return user

    def rename(self, user_id: str, name: str) -> dict | None:
        user = self.get(user_id)
        if user is None:
            return None
        user["name"] = name.strip()[:24].strip()
        self.store.put(USERS, user_id, user)
        return user

    def set_history_visibility(self, user_id: str, visibility: str) -> dict | None:
        """Whether this account's history is listed to other people (docs/share-replays.md)."""
        assert visibility in ("public", "private"), visibility
        user = self.get(user_id)
        if user is None:
            return None
        user["history_visibility"] = visibility
        self.store.put(USERS, user_id, user)
        return user

    def set_report_emails(self, user_id: str, enabled: bool) -> dict | None:
        """Whether this account is emailed when one of its problem reports is
        closed (docs/app-health.md "Reporter loop"). Absent = on."""
        user = self.get(user_id)
        if user is None:
            return None
        user["report_emails"] = bool(enabled)
        self.store.put(USERS, user_id, user)
        return user

    def set_hidden(self, user_id: str, game_id: str, hidden: bool) -> dict | None:
        """Hide one game from (or return it to) this account's public history."""
        user = self.get(user_id)
        if user is None:
            return None
        games = set(user.get("hidden_games") or [])
        (games.add if hidden else games.discard)(game_id)
        user["hidden_games"] = sorted(games)
        self.store.put(USERS, user_id, user)
        return user

    def set_token_art(self, user_id: str, signature: str, choice: dict | None) -> dict | None:
        """This account's standing preference for a token signature
        (`token_art.signature`) — the default before a deck's own override
        (`decks.Deck.token_art`, `docs/decks.md "Token art"`). `choice=None` clears
        it back to the system default (oldest Scryfall print)."""
        user = self.get(user_id)
        if user is None:
            return None
        art = dict(user.get("token_art") or {})
        if choice is None:
            art.pop(signature, None)
        else:
            art[signature] = choice
        user["token_art"] = art
        self.store.put(USERS, user_id, user)
        return user

    def set_mats(self, user_id: str, prefs: dict) -> dict | None:
        """This account's playmat preferences (`mats.normalize_prefs`; `docs/board-ui.md
        "Playmats"`): a default choice, one per commander, and whether
        opponents see it. Replaces the whole record."""
        user = self.get(user_id)
        if user is None:
            return None
        user["mats"] = normalize_prefs(prefs)
        self.store.put(USERS, user_id, user)
        return user

    def search(self, text: str, limit: int = 20) -> list[dict]:
        """Accounts whose display name contains `text` (case-insensitive); [] for a blank query."""
        needle = text.strip().lower()
        if not needle:
            return []
        hits = [u for u in self.list() if needle in (u.get("name") or "").lower()]
        return hits[:limit]

    def set_password(self, user_id: str, password: str | None) -> dict | None:
        """Set (or clear, with None) the user's password hash."""
        user = self.get(user_id)
        if user is None:
            return None
        if password:
            user["password"] = hash_password(password)
        else:
            user.pop("password", None)
        self.store.put(USERS, user_id, user)
        return user

    def touch(self, user: dict) -> None:
        """Stamp `last_seen` on a row the caller already read, at most every
        ten minutes; no read of its own."""
        if time.time() - float(user.get("last_seen") or 0) > 600:
            user["last_seen"] = time.time()
            self.store.put(USERS, user["user_id"], user)


# ---------- passwords ----------
#
# Optional, additive: magic links stay the account-creation and reset path
# (a "forgot password" IS a magic link), a password just skips the inbox on
# sign-in. Stdlib only, like the rest of auth: scrypt (memory-hard) with a
# per-user salt, stored on the user row as "scrypt$<salt>$<hash>".

PASSWORD_MIN = 8


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str | None) -> bool:
    if not stored or not password:
        return False
    try:
        algo, salt_hex, digest_hex = stored.split("$")
        if algo != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except ValueError:
        return False


# ---------- allowlist ----------


class Allowlist:
    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()

    def _doc(self) -> list[str]:
        doc = self.store.get(AUTH, "allowlist") or {}
        return [e for e in doc.get("emails", []) if e]

    def emails(self) -> list[str]:
        env = [e.strip().lower() for e in os.environ.get("FULLPOD_ALLOWLIST", "").split(",") if e.strip()]
        return sorted(set(env) | set(self._doc()) | ({owner_email()} if owner_email() else set()))

    def allows(self, email: str) -> bool:
        return email.strip().lower() in self.emails()

    def add(self, email: str) -> list[str]:
        emails = set(self._doc()) | {email.strip().lower()}
        self.store.put(AUTH, "allowlist", {"emails": sorted(emails)})
        return self.emails()

    def remove(self, email: str) -> list[str]:
        emails = set(self._doc()) - {email.strip().lower()}
        self.store.put(AUTH, "allowlist", {"emails": sorted(emails)})
        return self.emails()


# ---------- magic links ----------


class MagicLinks:
    """Single-use, 15-minute tokens stored hashed; the sender decides delivery."""

    def __init__(self, store: DocumentStore | None = None, sender: Sender | None = None):
        self.store = store or default_store()
        self.sender = sender or make_sender(self.store)
        self._rate: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _limited(self, key: str, limit: int, window: float) -> bool:
        now = time.time()
        with self._lock:
            hits = [t for t in self._rate.get(key, []) if now - t < window]
            self._rate[key] = hits
            if len(hits) >= limit:
                return True
            hits.append(now)
            return False

    def limited(self, key: str, limit: int, window: float) -> bool:
        """Public face of the rate limiter (password sign-in shares it)."""
        return self._limited(key, limit, window)

    def request(
        self,
        email: str,
        ip: str,
        public_url: str,
        allowlist: Allowlist,
        *,
        next_hash: str | None = None,
        open_signup: bool = False,
    ) -> dict:
        """Always returns ok (no account enumeration); side effects only for
        allowlisted mail, or any address with `open_signup` (the flag).
        `next_hash` (e.g. "#t/ABC123") is where the link lands after signing
        in — a table invite."""
        email = email.strip().lower()
        if not email or "@" not in email:
            return {"ok": True}
        if self._limited(f"email:{email}", 3, 15 * 60) or self._limited(f"ip:{ip}", 20, 3600):
            return {"ok": True, "limited": True}
        if not open_signup and not allowlist.allows(email):
            self.store.append(REQUESTS_LOG, {"email": email, "ip": ip, "ts": time.time()})
            return {"ok": True}
        raw = secrets.token_urlsafe(32)
        self.store.put(
            AUTH,
            f"token:{_h(raw)}",
            {
                "email": email,
                "expires": time.time() + TOKEN_MINUTES * 60,
                "used": False,
                "created": time.time(),
                **({"next": next_hash} if next_hash else {}),
            },
        )
        link = f"{public_url.rstrip('/')}/auth/verify?token={raw}"
        self.sender.send(email, link)
        return {"ok": True, "sent": self.sender.kind}

    def open_signin(self, email: str, ip: str, allowlist: Allowlist, users: UserStore) -> dict | None:
        """The `open_signin` feature flag: create the account and treat the
        email as verified. Rate-limited per IP like link requests; the address
        joins the allowlist so it still works once the flag is off. None =
        refused (bad address or limited)."""
        email = email.strip().lower()
        if not email or "@" not in email or self._limited(f"ip:{ip}", 20, 3600):
            return None
        if not allowlist.allows(email):
            allowlist.add(email)
        user = users.upsert_by_email(email)
        logger.info("open sign-in: %s from %s", email, ip)
        return user

    def verify(self, raw: str) -> str | None:
        """Email for a valid token (burning it), else None."""
        doc = self.verify_full(raw)
        return doc["email"] if doc else None

    def verify_full(self, raw: str) -> dict | None:
        """The token's record for a valid token (burning it): email, and
        `next` when the link was an invite to somewhere."""
        if not raw:
            return None
        key = f"token:{_h(raw)}"
        doc = self.store.get(AUTH, key)
        if not doc or doc.get("used") or float(doc.get("expires", 0)) < time.time():
            return None
        self.store.put(AUTH, key, {**doc, "used": True, "used_at": time.time()})
        return doc


class AccessTokens:
    """Personal access tokens for headless clients (scripts, CI, the feedback
    queue's consumer): `fp_` + 32 url-safe bytes, shown once, stored hashed
    beside the magic-link tokens, sent as `Authorization: Bearer`. A token is
    the user, with everything the cookie would allow — revoke it here."""

    PREFIX = "fp_"

    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()

    def create(self, user_id: str, label: str) -> tuple[str, dict]:
        raw = self.PREFIX + secrets.token_urlsafe(32)
        key = _h(raw)
        rec = {
            "id": key[:12],
            "key": key,  # the document id; never listed
            "user_id": user_id,
            "label": (label or "").strip()[:80] or "token",
            "created": time.time(),
            "last_used": None,
            "revoked": False,
        }
        self.store.put(AUTH, f"pat:{key}", rec)
        return raw, self._public(rec)

    def resolve(self, raw: str | None) -> str | None:
        """The user id a presented token belongs to, else None; stamps last_used."""
        if not raw or not raw.startswith(self.PREFIX):
            return None
        key = f"pat:{_h(raw)}"
        doc = self.store.get(AUTH, key)
        if not doc or doc.get("revoked"):
            return None
        if (doc.get("last_used") or 0) < time.time() - 60:
            self.store.put(AUTH, key, {**doc, "last_used": time.time()})
        return doc["user_id"]

    def list(self, user_id: str) -> list[dict]:
        return sorted(
            (self._public(d) for d in self._mine(user_id)),
            key=lambda d: d.get("created") or 0,
        )

    def revoke(self, user_id: str, token_id: str) -> bool:
        for d in self._mine(user_id):
            if d.get("id") == token_id:
                self.store.put(AUTH, f"pat:{d['key']}", {**d, "revoked": True, "revoked_at": time.time()})
                return True
        return False

    def _mine(self, user_id: str) -> list[dict]:
        return [d for d in self.store.list(AUTH, where={"user_id": user_id}) if d.get("key") and not d.get("revoked")]

    @staticmethod
    def _public(rec: dict) -> dict:
        return {k: v for k, v in rec.items() if k != "key"}


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class Sender:
    kind = "none"

    def send(self, email: str, link: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def notify(self, email: str, subject: str, text: str) -> None:
        """An owner notice (the daily health digest). Without a mail provider
        it goes to the log and the admin page, like the magic links do."""
        logger.warning("NOTICE for %s: %s\n%s", email, subject, text)


class PasteSender(Sender):
    """No mail provider: the link is logged and listed on the owner's admin page."""

    kind = "paste"

    def __init__(self, store: DocumentStore):
        self.store = store

    def send(self, email: str, link: str) -> None:
        logger.warning("MAGIC LINK for %s: %s", email, link)
        doc = self.store.get(AUTH, "pending") or {"links": []}
        links = [x for x in doc["links"] if time.time() - x["ts"] < TOKEN_MINUTES * 60 and x["email"] != email]
        links.append({"email": email, "link": link, "ts": time.time()})
        self.store.put(AUTH, "pending", {"links": links})

    def pending(self) -> list[dict]:
        doc = self.store.get(AUTH, "pending") or {"links": []}
        return [x for x in doc["links"] if time.time() - x["ts"] < TOKEN_MINUTES * 60]

    def notify(self, email: str, subject: str, text: str) -> None:
        super().notify(email, subject, text)
        doc = self.store.get(AUTH, "notices") or {"notices": []}
        notices = doc["notices"][-9:] + [{"email": email, "subject": subject, "text": text, "ts": time.time()}]
        self.store.put(AUTH, "notices", {"notices": notices})

    def notices(self) -> list[dict]:
        return list((self.store.get(AUTH, "notices") or {"notices": []})["notices"])


class ResendSender(Sender):
    kind = "resend"

    def __init__(self, api_key: str, sender: str, post=None):
        self.api_key = api_key
        self.sender = sender
        self.post = post or self._post

    def send(self, email: str, link: str) -> None:
        self.post(
            {
                "from": self.sender,
                "to": [email],
                "subject": "Your Full Pod sign-in link",
                "text": f"Tap to sign in (valid {TOKEN_MINUTES} minutes):\n\n{link}\n\nIf you didn't ask for this, ignore it.",
            }
        )

    def notify(self, email: str, subject: str, text: str) -> None:
        self.post({"from": self.sender, "to": [email], "subject": subject, "text": text})

    def _post(self, body: dict) -> None:
        # Resend is behind Cloudflare, which rejects urllib's default User-Agent
        # from datacenter IPs (Fly) with an opaque "error code: 1010" 403.
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "fullpod-server/1 (+https://github.com/narfman0/fullpod)",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                assert r.status < 300, f"resend: HTTP {r.status}"
                rid = json.loads(r.read() or b"{}").get("id")
            # The link itself is never logged; the id is what to look up in Resend's dashboard.
            logger.info("resend: sent %r to %s (id %s)", body["subject"], body["to"][0], rid)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"resend: HTTP {e.code}: {e.read()[:300]!r}") from e


def make_sender(store: DocumentStore) -> Sender:
    """Resend whenever its key is configured; otherwise the owner couriers links."""
    key = os.environ.get("RESEND_API_KEY", "").strip()
    if key:
        return ResendSender(key, os.environ.get("FULLPOD_MAIL_FROM", "Full Pod <login@fullpod.local>"))
    return PasteSender(store)


# ---------- per-user budgets ----------


def user_budgets() -> tuple[float | None, float | None]:
    def f(var: str, default: str) -> float | None:
        v = os.environ.get(var, default).strip()
        return float(v) if v and v.lower() != "none" else None

    return f("FULLPOD_USER_DAILY_BUDGET_USD", "2"), f("FULLPOD_USER_MONTHLY_BUDGET_USD", "20")
