# Pay as you go: a per-account credit balance that LLM features draw down, so spend is bounded by what people put in — mechanics first, real payments later

Owner (2026-09-18): "another follow-on is a costing structure where users
pay as they go and use credits, though just build out the feature first
so I can try it. LLMs are expensive so we need to make sure we don't blow
our budget and users can pay as they go." Follow-on to
`todo/game-review.md` and `todo/deck-strengthen.md`, which add the first
LLM features that cost more than a Haiku game each.

Two things at once, kept apart: **bounding our spend** (the box's budget
is our money; a credit is a promise we can always keep) and **letting
people buy more** (their money; a payment provider, later). This task
builds the balance, the charging and the owner's tools; nothing here
takes a card number. "No prod deploy yet" (`AGENTS.md`) makes real
payments moot for now anyway.

## What exists

- The usage ledger: every call, its USD estimate, user and `game_id`
  (`docs/cost-and-usage.md`, `usage.py`). Per-user daily/monthly caps
  (`FULLPOD_USER_DAILY_BUDGET_USD` 2 / `FULLPOD_USER_MONTHLY_BUDGET_USD`
  20), one cap for every pro user, and a global daily cap; all enforced
  by `check_budget` → 402 before a spend starts, never mid-game.
- Plans: `free` (CPU only, $0) and `pro` (LLM within caps); the owner
  flips them on the Admin page (`docs/game-runtime.md` "Plans").
- `/api/me` carries `budget: {daily_usd, monthly_usd, today_usd,
  month_usd}`; the lobby pill shows today's spend and turns amber at 80 %.

Caps are a ceiling on loss; they are not a balance. A person can't buy
more, the owner can't grant more to one person without changing the env
for all, and there is nothing to tie a payment to.

## What to build

1. **A balance.** `credits` on the user record in USD (the ledger is
   already in USD estimates; a "credit" unit that isn't a cent invites a
   second exchange rate — if the owner wants a friendlier unit later, it's
   a rendering). A **credits ledger** beside the usage ledger —
   `{ts, user_id, delta_usd, reason: grant|purchase|charge|refund|
   adjust, ref: game_id | review id | …, by}` — append-only; the
   balance is its sum (cached on the user record, recomputable). The
   usage ledger stays what it is (what calls cost us); the credits
   ledger is what we charged whom.
2. **Charging.** Every LLM spend has a payer already (AI seats are
   charged to the human who started the game). Charge at the seam:
   when a usage row lands with a user, post a matching `charge` — at
   cost for now (`FULLPOD_CREDIT_MARKUP`, default 1.0, so a margin is a
   config change, not a feature). Games are open-ended, so **reserve
   then settle**: `check_budget` becomes "balance minus reservations
   covers a typical game / a review / a strengthen" (fixed estimates
   per kind, measured: Haiku 1v1 ≈ $0.06, review ≈ $0.10, strengthen
   ≈ $0.30); a running game that exhausts the balance keeps going to the
   end (the existing rule — never strand a game — and the reservation is
   what keeps the overrun small), and the seat goes CPU/autopilot only
   if the overrun passes a hard multiple. Free plan: no balance, no LLM,
   as today.
3. **Grants.** Owner tools, CLI first per the rule in force
   (`AGENTS.md` "Server maintenance … are CLI tools"): `client.py credits
   grant <user> <usd> --reason`, `credits show <user>`, `credits list`;
   the Admin page gets the same as buttons (it already has plan and a
   spend table). A **signup grant** (`FULLPOD_SIGNUP_CREDIT_USD`, default
   0 until the owner wants it) and a **monthly pro grant** replace the
   monthly cap as the way pro users get their $20 — the cap becomes a
   safety net over the balance, not the allowance.
4. **Player view.** `/api/me` carries `credits: {balance_usd,
   reserved_usd, month_charged_usd}`; the lobby pill shows the balance
   ("$3.40 left") instead of today's spend for non-owners; each LLM
   action states its cost before it runs ("Review this game · ~$0.10");
   an account page section lists the credits ledger. 402 messages say
   "not enough credit" and what the action would have cost, not "daily
   budget reached".
5. **Bounding us.** The global daily cap stays and stays first: no
   balance lets anyone spend past the box's own limit. Add the sum of
   outstanding balances to `GET /api/usage` (our liability) and to the
   daily digest (`docs/app-health.md`) so the owner sees it move.

## Payments (explicitly later, but leave the seam)

A `purchase` row with a `ref` of the provider's payment id is the whole
integration surface; a webhook handler that posts it is the follow-up,
after a prod host exists and the owner picks a provider. Don't add a
provider SDK, a checkout page or a price list now — a "Buy credits"
button that opens a "not yet — ask the owner" note is enough to try the
flow end to end.

## Not in scope

- Real money, refund policy, tax, invoices.
- Per-feature prices that differ from cost (that's the markup knob and
  a doc).
- Rate limits (a balance bounds total spend, not burst — a follow-up if
  someone drains $20 in an hour and it matters).

## Done looks like

`docs/credits.md` (balance and ledger, reserve/settle with the
estimates, grants, the markup and bounding rules, the payment seam left
open), `docs/cost-and-usage.md` "Budgets" rewritten to say caps are the
safety net and credits the allowance; this file deleted; tests for
reserve/settle around a game (an overrun settles once, never twice; a
finished game releases its reservation), grants, and that 402 lands
before a spend and not during one; and the owner grants themself $5 on
`fullpod-dev`, plays a Haiku game, reviews it, and watches the balance
move by what the ledger says it cost.
