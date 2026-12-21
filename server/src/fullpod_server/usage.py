"""Token + cost ledger: every LLM call (pilot decisions, gameplans, deck
drafts) is appended to ~/.fullpod/usage.jsonl with its USD estimate, so
spend is visible and a daily budget can refuse new games/generation before
the bill runs away. Per-user attribution uses the player display name until
accounts exist. A row that lands with a real account is also the seam where
that account is charged (`credits.py`, docs/credits.md): what a call cost us
here, what we charged for it there.

Prices: a call is priced by its provider when it reports a charge
(`Completion.usd`: OpenRouter does); otherwise by the Anthropic first-party
table below, per MTok (input, output), cache reads 0.1x input, cache writes
1.25x input (5-minute TTL). Unknown models are recorded with usd=0 and
priced=false so they still show up.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from fullpod_server.credits import CreditLedger
from fullpod_server.credits import credits as credit_ledger
from fullpod_server.paths import data_path
from fullpod_server.prom import counters
from fullpod_server.storage import DocumentStore, default_store

if TYPE_CHECKING:
    from fullpod_server.llm import Completion

LEDGER_PATH = data_path("usage.jsonl")  # legacy JSONL, imported once
USAGE_LOG = "usage"
# Running totals kept beside the log (#132), so no request and no pilot
# decision reads the whole log: `month:<YYYY-MM>` (the box), `user:<id>:<YYYY-MM>`
# (one account) — each a month's USD and its days' — and `game:<id>` (one
# game's spend, History's `usd`). `built` marks that the log was folded in once.
ROLLUPS = "usage_rollups"
ROLLUPS_BUILT = "built"
DAILY_BUDGET_USD = float(os.environ["FULLPOD_DAILY_BUDGET_USD"]) if os.environ.get("FULLPOD_DAILY_BUDGET_USD") else None

PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-sonnet-4-6": (3.00, 15.00),
}
CACHE_READ_MULT = 0.10
CACHE_WRITE_MULT = 1.25


def price_for(model: str) -> tuple[float, float] | None:
    for key, price in PRICES_PER_MTOK.items():
        if model.startswith(key):
            return price
    return None


def estimate_usd(
    model: str, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0
) -> float | None:
    """USD for one call; input_tokens is the UNCACHED remainder. None if the model is unpriced."""
    price = price_for(model)
    if price is None:
        return None
    inp, out = price
    return (
        input_tokens * inp
        + cache_read * inp * CACHE_READ_MULT
        + cache_write * inp * CACHE_WRITE_MULT
        + output_tokens * out
    ) / 1_000_000


class UsageLedger:
    def __init__(
        self,
        store: DocumentStore | None = None,
        daily_budget_usd: float | None = DAILY_BUDGET_USD,
        credits: CreditLedger | None = None,
    ):
        self.store = store or default_store()
        self.daily_budget_usd = daily_budget_usd
        # What a call costs us is this ledger; what we charge the account it
        # belongs to is the credits ledger (docs/credits.md). Recording is the
        # seam between them: one usage row in, one `charge` row out.
        self.credits = credits or CreditLedger(self.store)
        self._lock = threading.Lock()

    def import_legacy_file(self, path: Path = LEDGER_PATH) -> int:
        if not path.exists() or self.store.rows(USAGE_LOG):
            return 0
        n = 0
        for line in path.read_text().splitlines():
            try:
                self.store.append(USAGE_LOG, json.loads(line))
                n += 1
            except ValueError:
                continue
        return n

    def record(
        self,
        kind: str,
        model: str,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read: int = 0,
        cache_write: int = 0,
        user: str | None = None,
        game_id: str | None = None,
        seat: str | None = None,
        provider: str = "anthropic",
        usd: float | None = None,
    ) -> dict:
        """`usd` is the provider's own charge when it reports one; else the rate table estimates."""
        if usd is None:
            usd = estimate_usd(model, input_tokens, output_tokens, cache_read, cache_write)
        row = {
            "ts": time.time(),
            "kind": kind,
            "provider": provider,
            "model": model,
            "input_tokens": input_tokens,
            "cache_read": cache_read,
            "cache_write": cache_write,
            "output_tokens": output_tokens,
            "usd": round(usd, 6) if usd is not None else 0.0,
            "priced": usd is not None,
            "user": user or "anon",
            "game_id": game_id,
            "seat": seat,
        }
        with self._lock:
            self._ensure_rollups()
            self.store.append(USAGE_LOG, row)
            self._roll(row)
        self.credits.charge_for_usage(row)
        counters.inc("fullpod_llm_calls_total", kind=kind)
        counters.inc("fullpod_llm_usd_total", row["usd"], kind=kind)
        return row

    def record_completion(self, kind: str, completion: Completion, **attrs) -> dict:
        """One row for one `Provider` call."""
        u = completion.usage
        return self.record(
            kind,
            completion.model,
            input_tokens=u.input_tokens,
            output_tokens=u.output_tokens,
            cache_read=u.cache_read,
            cache_write=u.cache_write,
            provider=completion.provider,
            usd=completion.usd,
            **attrs,
        )

    def rows(self) -> list[dict]:
        """Every row ever recorded: the owner's reports only (`summary`, the
        health page, the digest), always in a thread. A request or a pilot
        decision reads the rollups instead (`budget`, `user_summary`,
        `game_spend`)."""
        return self.store.rows(USAGE_LOG)

    # ---- rollups (#132) ----

    @staticmethod
    def _keys(row: dict) -> list[tuple[str, dict]]:
        """The rollup documents one row adds to: (doc id, identity fields)."""
        d = datetime.fromtimestamp(float(row.get("ts") or 0), UTC)
        month = d.strftime("%Y-%m")
        user = row.get("user") or "anon"
        keys = [
            (f"month:{month}", {"kind": "month", "month": month}),
            (f"user:{user}:{month}", {"kind": "user", "user": user, "month": month}),
        ]
        if row.get("game_id"):
            keys.append((f"game:{row['game_id']}", {"kind": "game", "game_id": row["game_id"]}))
        return keys

    @staticmethod
    def _add(doc: dict, row: dict) -> dict:
        usd = float(row.get("usd") or 0)
        day = datetime.fromtimestamp(float(row.get("ts") or 0), UTC).strftime("%d")
        doc["usd"] = round(float(doc.get("usd") or 0) + usd, 6)
        doc["calls"] = int(doc.get("calls") or 0) + 1
        if doc.get("kind") != "game":
            days = doc.setdefault("days", {})
            days[day] = round(float(days.get(day) or 0) + usd, 6)
        return doc

    def _roll(self, row: dict) -> None:
        """Add one row to its rollups; `_lock` held."""
        for doc_id, ident in self._keys(row):
            doc = self.store.get(ROLLUPS, doc_id) or dict(ident)
            self.store.put(ROLLUPS, doc_id, self._add(doc, row))

    def _ensure_rollups(self) -> None:
        """Fold the whole log into the rollups once per store (`_lock` held):
        the first boot after they shipped, or a store copied without them."""
        if getattr(self, "_built", False):
            return
        if self.store.get(ROLLUPS, ROLLUPS_BUILT) is None:
            docs: dict[str, dict] = {}
            for r in self.store.rows(USAGE_LOG):
                for doc_id, ident in self._keys(r):
                    self._add(docs.setdefault(doc_id, dict(ident)), r)
            for doc_id, doc in docs.items():
                self.store.put(ROLLUPS, doc_id, doc)
            self.store.put(ROLLUPS, ROLLUPS_BUILT, {"docs": len(docs), "ts": time.time()})
        self._built = True

    def ensure_rollups(self) -> None:
        """At boot, in a thread: build the rollups before any request asks."""
        with self._lock:
            self._ensure_rollups()

    def _rollup(self, doc_id: str) -> dict:
        if not getattr(self, "_built", False):
            self.ensure_rollups()
        return self.store.get(ROLLUPS, doc_id) or {}

    @staticmethod
    def _today_and_month(doc: dict, day: str) -> tuple[float, float]:
        return float((doc.get("days") or {}).get(day) or 0), float(doc.get("usd") or 0)

    def budget(self, now: float | None = None) -> dict:
        """The box's spend today and this month and where it stands against
        the daily budget: one rollup read, what `check_budget` and every
        pilot decision ask."""
        d = datetime.fromtimestamp(now or time.time(), UTC)
        today, month = self._today_and_month(self._rollup(f"month:{d:%Y-%m}"), d.strftime("%d"))
        return {
            "today_usd": round(today, 4),
            "month_usd": round(month, 4),
            "daily_budget_usd": self.daily_budget_usd,
            "over_budget": self.daily_budget_usd is not None and today >= self.daily_budget_usd,
            "budget_warning": self.daily_budget_usd is not None and today >= 0.8 * self.daily_budget_usd,
        }

    def game_spend(self, game_ids) -> dict[str, float]:
        """game_id -> USD for these games (a page of History): one filtered read."""
        ids = tuple(dict.fromkeys(g for g in game_ids if g))
        if not ids:
            return {}
        if not getattr(self, "_built", False):
            self.ensure_rollups()
        return {
            d["game_id"]: float(d.get("usd") or 0)
            for d in self.store.list(ROLLUPS, where={"kind": "game", "game_id": ids})
        }

    def summary(self, now: float | None = None) -> dict:
        now = now or time.time()
        day = datetime.fromtimestamp(now, UTC).date()
        month = (day.year, day.month)
        today = this_month = total = 0.0
        by_kind: dict[str, float] = {}
        by_user: dict[str, float] = {}
        by_provider: dict[str, float] = {}
        calls = 0
        for r in self.rows():
            usd = float(r.get("usd") or 0)
            d = datetime.fromtimestamp(r["ts"], UTC).date()
            total += usd
            calls += 1
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0.0) + usd
            provider = r.get("provider") or "anthropic"  # rows from before the seam
            by_provider[provider] = by_provider.get(provider, 0.0) + usd
            by_user[r.get("user") or "anon"] = by_user.get(r.get("user") or "anon", 0.0) + usd
            if d == day:
                today += usd
            if (d.year, d.month) == month:
                this_month += usd
        # No cache-hit rate here: the models we run are too small for prompt
        # caching to move the bill, so the number was noise and its alert a
        # false alarm (owner, 2026-09-20). cache_read/cache_write stay on the
        # rows because they price the calls.
        return {
            "today_usd": round(today, 4),
            "month_usd": round(this_month, 4),
            "total_usd": round(total, 4),
            "calls": calls,
            "by_kind": {k: round(v, 4) for k, v in sorted(by_kind.items())},
            "by_user": {k: round(v, 4) for k, v in sorted(by_user.items())},
            "by_provider": {k: round(v, 4) for k, v in sorted(by_provider.items())},
            # What we owe people: the sum of the balances still in credit
            # (docs/credits.md). Our liability, next to our spend.
            "credit_liability_usd": self.credits.liability_usd(),
            "daily_budget_usd": self.daily_budget_usd,
            "over_budget": self.daily_budget_usd is not None and today >= self.daily_budget_usd,
            "budget_warning": self.daily_budget_usd is not None and today >= 0.8 * self.daily_budget_usd,
        }

    def user_summary(self, user_id: str, now: float | None = None) -> dict:
        """One account's spend today and this month: one rollup read."""
        d = datetime.fromtimestamp(now or time.time(), UTC)
        today, month = self._today_and_month(self._rollup(f"user:{user_id}:{d:%Y-%m}"), d.strftime("%d"))
        return {"today_usd": round(today, 4), "month_usd": round(month, 4)}

    def over_budget(self) -> bool:
        return bool(self.budget()["over_budget"])


_LEDGER: UsageLedger | None = None


def ledger() -> UsageLedger:
    """Process-wide ledger (generators record into it without plumbing)."""
    global _LEDGER
    if _LEDGER is None:
        _LEDGER = UsageLedger(credits=credit_ledger())
    return _LEDGER
