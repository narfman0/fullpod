"""Pay as you go (docs/credits.md): a per-account balance in USD that every
LLM spend draws down, so what an account can cost us is bounded by what has
been put into it.

Two ledgers, kept apart. The usage ledger (`usage.py`) is what the calls cost
*us*; this one is what we charged *whom* — append-only rows
`{ts, user_id, delta_usd, reason, ref, by}` whose sum is the balance (cached
on the user record, recomputable from the rows at any time). Charging happens
at the seam: every usage row that lands with a real account posts a matching
`charge` at cost (`FULLPOD_CREDIT_MARKUP`, 1.0 — a margin is a config change,
not a feature).

Games are open-ended, so spend is *reserved then settled*: a game reserves
what a typical one costs when it starts (`ESTIMATE_USD`), its actual charges
eat into that reservation as they land, and the rest is released when the
game ends. A running game that exhausts a balance still plays to the end —
never strand a game — and only an overrun past `OVERRUN_MULTIPLE` puts its
pilots on autopilot.

Grants are the allowance: a signup grant and a monthly grant for pro
accounts, both posted lazily and keyed by their `ref` so they land exactly
once (`ensure_grants`), plus whatever the owner grants by hand
(`client.py credits grant`, the Admin page). A payment provider, when there
is one, posts a `purchase` row with its payment id as the `ref` — that row is
the whole integration surface.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fullpod_server.auth import OWNER_ID, UserStore, effective_plan
from fullpod_server.oplog import log_event
from fullpod_server.storage import DocumentStore, default_store

logger = logging.getLogger(__name__)

CREDITS_LOG = "credits"
REASONS = ("grant", "purchase", "charge", "refund", "adjust")


class NotEnoughCredit(Exception):
    """A reservation the account's available credit does not cover (`reserve(strict=True)`)."""


def _f(var: str, default: str) -> float:
    return float(os.environ.get(var, default).strip() or default)


def markup() -> float:
    """What we charge per dollar of API spend. 1.0 = at cost."""
    return _f("FULLPOD_CREDIT_MARKUP", "1")


def signup_credit_usd() -> float:
    """What a new account is granted on its first sign-in (0 = nothing)."""
    return _f("FULLPOD_SIGNUP_CREDIT_USD", "0")


def monthly_credit_usd(plan: str = "pro") -> float:
    """What an account on `plan` is granted each calendar month — the
    allowance the per-user monthly cap used to be. Sized under what the plan
    costs on Patreon (docs/plans.md); the free plan gets none."""
    if plan == "pro":
        return _f("FULLPOD_MONTHLY_CREDIT_USD", "5")
    if plan == "supporter":
        return _f("FULLPOD_SUPPORTER_MONTHLY_CREDIT_USD", "1")
    return 0.0


def overrun_multiple() -> float:
    """How far past its reservation a game may run on an empty balance before
    its pilots fall back to autopilot."""
    return _f("FULLPOD_CREDIT_OVERRUN_MULTIPLE", "3")


# What one LLM action is expected to cost, measured (docs/cost-and-usage.md):
# reserved before an open-ended one starts, and quoted to the player before
# they ask for it. A game is priced per LLM seat: the measured number is a
# Haiku 1v1, and a pod with three pilots makes about three times the calls
# (unmeasured past 1v1 — docs/plans.md "Known limits"). A one-call action (a review, a strengthen pass) reserves
# nothing — its estimate is the affordability test and the quoted price, and
# the charge lands when the call does.
ESTIMATE_USD = {"game": 0.06, "review": 0.10, "strengthen": 0.30, "gameplan": 0.05}


def estimate_usd(kind: str, units: int = 1, plans: int = 0) -> float:
    """What `units` of `kind` are expected to cost; an unnamed kind is priced
    as a game. A game's unit is one LLM seat; `plans` is how many gameplans it
    will generate for its seats first (a player's own deck with none yet)."""
    return round(ESTIMATE_USD.get(kind, ESTIMATE_USD["game"]) * max(1, units) + ESTIMATE_USD["gameplan"] * plans, 6)


@dataclass
class Reservation:
    """One open-ended action's hold on a balance. Its charges land against it
    as they happen, so what it still holds shrinks as the real cost arrives."""

    ref: str
    user_id: str
    kind: str
    estimate_usd: float
    ts: float = field(default_factory=time.time)
    charged_usd: float = 0.0

    @property
    def outstanding_usd(self) -> float:
        return max(0.0, self.estimate_usd - self.charged_usd)

    @property
    def overrun(self) -> bool:
        return self.charged_usd > self.estimate_usd * overrun_multiple()


class CreditLedger:
    def __init__(self, store: DocumentStore | None = None, users: UserStore | None = None):
        self.store = store or default_store()
        self.users = users or UserStore(self.store)
        self._lock = threading.Lock()
        self._reservations: dict[str, Reservation] = {}

    # ---- the ledger ----

    def post(self, user_id: str, delta_usd: float, reason: str, *, ref: str | None = None, by: str = "system") -> dict:
        """Append one row and refresh the cached balance. Positive is money in
        (grant, purchase, refund), negative is money out (charge)."""
        with self._lock:
            return self._post(user_id, delta_usd, reason, ref=ref, by=by)

    def _post(self, user_id: str, delta_usd: float, reason: str, *, ref: str | None = None, by: str = "system") -> dict:
        """`post` with `_lock` already held, so a caller that must decide
        *whether* to post (`ensure_grants`) can hold the lock across both."""
        assert reason in REASONS, f"reason must be one of {REASONS}"
        row = {
            "ts": time.time(),
            "user_id": user_id,
            "delta_usd": round(float(delta_usd), 6),
            "reason": reason,
            "ref": ref,
            "by": by,
        }
        self.store.append(CREDITS_LOG, row)
        # The cached balance moves by this row; it is recomputed from the rows
        # only when there is none yet. Every post holds `_lock`, and nothing
        # else writes the field (a profile setter writes only its own, #134),
        # so the two agree — and a pilot decision's charge no longer reads
        # every row the account ever posted (#132). `ensure_grants` checks
        # the two against each other with the rows it reads anyway.
        user = self.users.get(user_id)
        if user is not None and "credits" in user:
            self.users.set_credits(user_id, float(user.get("credits") or 0.0) + row["delta_usd"])
        else:
            self.users.set_credits(user_id, self.recompute(user_id))
        return row

    def rows(self, user_id: str | None = None) -> list[dict]:
        return self.store.rows(CREDITS_LOG, where={"user_id": user_id} if user_id else None)

    def recompute(self, user_id: str) -> float:
        """The balance from the rows themselves — the cache is a convenience."""
        return round(sum(float(r.get("delta_usd") or 0) for r in self.rows(user_id)), 6)

    def balance_usd(self, user_id: str) -> float:
        user = self.users.get(user_id)
        if user is None or "credits" not in user:
            return self.recompute(user_id)
        return float(user.get("credits") or 0.0)

    def month_charged_usd(self, user_id: str, now: float | None = None) -> float:
        month = datetime.fromtimestamp(now or time.time(), UTC).date()
        total = 0.0
        for r in self.rows(user_id):
            if r.get("reason") != "charge":
                continue
            d = datetime.fromtimestamp(r["ts"], UTC).date()
            if (d.year, d.month) == (month.year, month.month):
                total -= float(r.get("delta_usd") or 0)
        return round(total, 6)

    def liability_usd(self) -> float:
        """What we owe everyone: the sum of the balances still in credit."""
        balances: dict[str, float] = {}
        for r in self.rows():
            balances[r["user_id"]] = balances.get(r["user_id"], 0.0) + float(r.get("delta_usd") or 0)
        return round(sum(b for b in balances.values() if b > 0), 4)

    # ---- reserve, charge, settle ----

    def reserve(
        self, user_id: str, kind: str, ref: str, units: int = 1, *, strict: bool = False, plans: int = 0
    ) -> Reservation:
        """Hold what `units` of `kind` typically cost against `user_id` until `settle`,
        plus `plans` gameplans the work will generate (`estimate_usd`).
        Reserving the same ref twice keeps the first hold (a resumed game is
        the same game). `strict` refuses a new hold the account's available
        credit does not cover (`NotEnoughCredit`), so starting and parking a
        game over and over cannot buy a fresh overrun allowance each time; the
        owner is uncapped."""
        with self._lock:
            held = self._reservations.get(ref)
            if held is None:
                need = estimate_usd(kind, units, plans)
                if strict and user_id != OWNER_ID and self.available_usd(user_id) < need:
                    raise NotEnoughCredit(
                        f"Not enough credit for this game's LLM seats (about ${need:.2f}); "
                        "free XMage-AI games still work."
                    )
                held = self._reservations[ref] = Reservation(ref, user_id, kind, need)
            return held

    def settle(self, ref: str) -> Reservation | None:
        """Release a reservation; None when there is nothing to release, so
        settling twice (a game that ends and then cleans up) is a no-op."""
        with self._lock:
            return self._reservations.pop(ref, None)

    def reservation(self, ref: str) -> Reservation | None:
        return self._reservations.get(ref)

    def reserved_usd(self, user_id: str) -> float:
        return round(sum(r.outstanding_usd for r in self._reservations.values() if r.user_id == user_id), 6)

    def available_usd(self, user_id: str) -> float:
        return round(self.balance_usd(user_id) - self.reserved_usd(user_id), 6)

    def charge(self, user_id: str, usd: float, *, ref: str | None = None) -> dict:
        """Draw `usd` of API spend (times the markup) out of a balance, and
        count it against the reservation the work is running under."""
        amount = round(float(usd) * markup(), 6)
        if ref is not None:
            held = self._reservations.get(ref)
            if held is not None:
                held.charged_usd = round(held.charged_usd + amount, 6)
        return self.post(user_id, -amount, "charge", ref=ref)

    def charge_for_usage(self, row: dict) -> dict | None:
        """The seam: one usage row in, one `charge` out. Rows with no account
        behind them (a gameplan warmed at boot, an anonymous call) and free
        rows charge nothing."""
        user_id = row.get("user") or ""
        usd = float(row.get("usd") or 0)
        if usd <= 0 or not user_id or self.users.get(user_id) is None:
            return None
        return self.charge(user_id, usd, ref=row.get("game_id") or None)

    def on_autopilot(self, user_id: str | None, ref: str) -> bool:
        """Has this game overrun its reservation far enough, on an empty
        balance, that its pilots should stop spending? The owner never is."""
        if not user_id or user_id == OWNER_ID:
            return False
        held = self._reservations.get(ref)
        return bool(held and held.overrun and self.balance_usd(user_id) <= 0)

    # ---- grants ----

    def grant(self, user_id: str, usd: float, *, reason: str = "grant", ref: str | None = None, by: str) -> dict:
        assert usd != 0, "a grant of nothing is not a grant"
        return self.post(user_id, usd, reason, ref=ref, by=by)

    def ensure_grants(self, user: dict, now: float | None = None) -> list[dict]:
        """The standing grants, posted lazily and exactly once each: the
        signup credit, and this calendar month's credit for the account's
        plan. Called wherever a balance is read or spent, so there is nothing
        to schedule — and from several requests at once, so the check and the
        append happen under one lock. A plan that rises mid-month is granted
        the difference (ref `monthly:<YYYY-MM>:<plan>`), so the month's total
        is the highest plan's allowance however the account got there.

        The part a Patreon pledge pays for — above what the plan the owner set
        by hand is worth — is keyed by the Patreon account, not this one (ref
        `monthly:<YYYY-MM>:patreon:<id>`): a pledge pays its plan's credit
        once a month in all, so linking it, collecting, unlinking and linking
        it again from the next account farms nothing (docs/plans.md)."""
        user_id = user["user_id"]
        posted = []
        signup = signup_credit_usd()
        plan = effective_plan(user)
        monthly = monthly_credit_usd(plan)
        month = datetime.fromtimestamp(now or time.time(), UTC).strftime("%Y-%m")
        # One lock over "is it there?" and the append: two requests arriving
        # together at the first touch of a month must not both see it missing
        # and both grant it.
        with self._lock:
            rows = self.rows(user_id)
            self._reconcile(user_id, rows)
            if signup > 0 and not any(r.get("ref") == "signup" for r in rows):
                posted.append(self._post(user_id, signup, "grant", ref="signup", by="system"))
            ref = f"monthly:{month}"
            mine = [r for r in rows if r.get("ref") == ref or str(r.get("ref")).startswith(ref + ":")]
            had = sum(float(r.get("delta_usd") or 0) for r in mine)
            owed = round(monthly - had, 6)
            if owed <= 0:
                return posted
            # What the account is owed without its pledge: the owner's plan.
            by_hand = round(max(0.0, monthly_credit_usd(_hand_plan(user)) - had), 6)
            if by_hand > 0:
                posted.append(self._post(user_id, by_hand, "grant", ref=f"{ref}:{plan}" if mine else ref, by="system"))
            pledge = (user.get("patreon") or {}) if owed > by_hand else {}
            if pledge.get("id") and pledge.get("plan") in ("supporter", "pro"):
                pledge_ref = f"{ref}:patreon:{pledge['id']}"
                paid = sum(
                    float(r.get("delta_usd") or 0) for r in self.store.rows(CREDITS_LOG, where={"ref": pledge_ref})
                )
                left = round(min(owed - by_hand, monthly_credit_usd(pledge["plan"]) - paid), 6)
                if left > 0:
                    posted.append(self._post(user_id, left, "grant", ref=pledge_ref, by="system"))
        return posted

    def _reconcile(self, user_id: str, rows: list[dict]) -> None:
        """The backstop under the cached balance (#134): with `_lock` held and
        the account's rows already read, put the cache back to their sum if
        it has drifted, and say so in the log — a drift means some writer
        put the field back from a stale read."""
        user = self.users.get(user_id)
        if user is None or "credits" not in user:
            return
        total = round(sum(float(r.get("delta_usd") or 0) for r in rows), 6)
        cached = float(user.get("credits") or 0.0)
        if abs(cached - total) > 1e-6:
            log_event(logger, "credits.drift", logging.WARNING, user=user_id, cached=cached, rows=total)
            self.users.set_credits(user_id, total)

    # ---- views ----

    def view(self, user_id: str) -> dict:
        """What `/api/me` carries: the balance, what is held, this month's
        charges, and what each LLM action costs."""
        return {
            "balance_usd": round(self.balance_usd(user_id), 4),
            "reserved_usd": round(self.reserved_usd(user_id), 4),
            "month_charged_usd": round(self.month_charged_usd(user_id), 4),
            "estimates_usd": dict(ESTIMATE_USD),
        }


def _hand_plan(user: dict) -> str:
    """The plan an account has without its Patreon pledge: what the owner set
    by hand (`effective_plan` is the higher of the two)."""
    return effective_plan({k: v for k, v in user.items() if k != "patreon"})


_CREDITS: CreditLedger | None = None


def credits() -> CreditLedger:
    """Process-wide ledger: one set of open reservations for the app."""
    global _CREDITS
    if _CREDITS is None:
        _CREDITS = CreditLedger()
    return _CREDITS
