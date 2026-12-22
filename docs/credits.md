# Credits: pay as you go — design (as built, 2026-09-19)

What an account can cost us is bounded by what has been put into it. A
credit is a promise we can always keep, so the box's own daily cap still
comes first: no balance lets anyone spend past it. Code: `credits.py`, the
seam in `usage.py`, the gate in `deps.py` (`check_budget` / `check_credit`),
the driver's reserve/settle in `xmage_game.py`, the CLI in `client.py`, the
player view in `routes/auth.py` and the owner's in `routes/admin.py`.

## Two ledgers

The usage ledger (`docs/cost-and-usage.md`) is what the calls cost **us**.
The credits ledger is what we charged **whom**: append-only rows
`{ts, user_id, delta_usd, reason, ref, by}` in the `credits` log, where
`reason` is one of `grant`, `purchase`, `charge`, `refund`, `adjust` and
`ref` says what it was for (a `game_id`, a payment id, the owner's note).
The balance is the sum of the rows, cached on the user record (`credits`)
and recomputable at any time (`CreditLedger.recompute`) — the rows are the
truth, the cache is a convenience. Each post moves the cache by its own
row, under the ledger's lock (a pilot decision's charge used to re-read
every row the account ever posted, #132); an account with no cache yet is
recomputed from its rows.

The ledger is the cache's only writer. Every other change to the user
record — a rename, mats, token art, report emails, history visibility, a
hidden game, a password, the plan, the role, the Patreon link, a sign-in's
`last_seen` — writes only its own field (`UserStore._write`, the store's
`patch`), never the whole record it read. A whole-record write from a
read taken before a charge landed used to put the old balance back, and
once the cache moved by delta that charge was lost for good: an account
renaming itself in a loop while its pilots played kept 19% of what it was
charged on sqlite and 56% on Postgres (#134). As a backstop,
`ensure_grants`, which reads the account's rows anyway, sets a cache that
disagrees with their sum back to it and logs `credits.drift`.

Everything is USD, because the usage ledger already is. A friendlier unit
("40 credits") would be a second exchange rate to keep honest; if the owner
wants one it is a rendering, not a second number.

## Charging

Every LLM spend already has a payer: AI seats are charged to the human who
started the game. So charging is the seam, not a feature — `UsageLedger.record`
posts a matching `charge` for every usage row that lands with a real
account, at cost times `FULLPOD_CREDIT_MARKUP` (default 1.0, so a margin is
a config change). A row with no account behind it (a gameplan generated
from the CLI, an unpriced model) charges nothing. A gameplan the driver
writes for an AI seat — an LLM seat on a player's own deck with no plan
written onto it or cached — is the game's: its row names the game's
creator and the game, so it is charged under the game's reservation and
counts against the per-user caps like the pilots' calls (#125). The owner is charged like anyone
else — their balance is real — but is never refused.

## Reserve, then settle

A game is open-ended: nobody knows what it will cost when it starts. So the
account's balance holds what a typical one costs for as long as it runs:

- `credits().reserve(user, "game", game_id, seats, strict=True)` when the
  driver starts (or resumes) a game with LLM seats; the hold is
  `ESTIMATE_USD["game"]` per seat. `strict` refuses a hold the balance minus
  the account's other holds does not cover (`NotEnoughCredit`, the game
  stops before the engine is asked for anything; the owner is uncapped). The
  routes have already 402'd such a start, so this is the backstop: without
  it, parking and resuming a game on an empty balance would buy a fresh
  overrun allowance every session.
- The game's own charges eat into its hold as they land, so a balance is
  never counted against twice: what is still held is
  `max(0, estimate − charged)`.
- `credits().settle(game_id)` in the driver's cleanup releases the rest.
  Settling twice is a no-op — a game that ended holds nothing.

`check_budget(svc, ident, kind)` asks whether the balance minus everything
this account's running work holds covers one more of `kind`, and 402s
before anything starts with what it would have cost. A one-call action (a
review) is charged the moment it happens, so its estimate is only the
affordability test — there is nothing open-ended to hold.

The measured estimates (`ESTIMATE_USD`):

| kind | USD | what it is |
|---|---|---|
| `game` | 0.06 | per LLM seat: a Haiku 1v1 (`docs/phase0-metrics.md`); a pod's check and hold multiply by its LLM seats (`plans.md`) |
| `review` | 0.10 | one after-action report (`docs/game-review.md`) |
| `strengthen` | 0.30 | one strengthen pass over a deck (`docs/deck-strengthen.md`) |

**A running game is never stranded.** Exhausting a balance mid-game does
not stop it: the reservation is what keeps the overrun small, and the game
plays to the end. Only two things stop the spending — the box's own daily
cap (`ledger().over_budget()`, everyone's ceiling) and an overrun past
`FULLPOD_CREDIT_OVERRUN_MULTIPLE` (default 3) times this game's estimate on
an empty balance, which puts that seat's pilot on autopilot (safe defaults)
with an `error` event saying so, exactly as the budget stop already did.

A free-plan account with no balance is refused before any of this
(`require_llm`, 403); one that holds credit — a signup grant, a top-up — has
LLM features until it is spent (`plans.md`).

## Who pays

A game's LLM spend is its creator's (`game.owner`): the pilots' usage rows
name that account, the reservation is held against it, and the autopilot
stop reads its balance. That holds across a park: a resumed game is the
same game and still the creator's, whichever of its people resumes it, so a
table's guest who picks the host's pod back up after a promotion pays
nothing and needs no credit. What keeps that from being a way to spend
someone else's credit is who may resume and what a resume checks
(`POST /api/games/{id}/resume`, `api.md`):

- Only the game's own people resume it — the owner, the creator, anyone
  seated; anyone else gets 404, public game or not.
- A resume that seats an LLM pilot — `?opponent=llm`, or a record whose AI
  seats already were pilots — passes the creator's account through
  `require_llm` and `check_budget` per LLM seat, exactly as a new game
  does, so `llm_owner_only` and an empty balance hold for a resume too.
- `?opponent=llm` is a new spend, not the continuation of one, so only the
  creator may ask for it.
- A seat that will need a new gameplan (`gameplan.needs_generation`: an
  LLM seat whose list came with no plan and has none cached — a precon's
  and a golden deck's reviewed plans come with them, so in practice a
  player's own deck) is priced on top of the seats — `check_budget(...,
  plans=n)` and the strict reservation both add `estimate_usd("gameplan")`
  per plan — and counts as one of the payer's hourly generations ("How
  often"). That holds for a new game, a table start and a resume that hands
  the CPU's seat to a pilot (`routes.games.gate_new_plans`). Counting a
  resume's new plans reads the whole record, so it comes after every
  refusal that needs no record — the checks above, the room check and the
  hourly resume limit — in a thread holding the encode slot (#134).

Billing whoever resumes was the other shape; it would have refused a guest
without credit the pod they were seated at.

## Granting

Grants are the allowance. Two are standing, posted lazily and keyed by
their `ref` so they land exactly once — there is nothing scheduled
(`CreditLedger.ensure_grants`, called wherever a balance is read or spent):

- **signup** (`FULLPOD_SIGNUP_CREDIT_USD`, default 0 — off until the owner
  wants it), ref `signup`.
- **monthly**, by plan (`FULLPOD_MONTHLY_CREDIT_USD`, default 5, for pro;
  `FULLPOD_SUPPORTER_MONTHLY_CREDIT_USD`, default 1, for supporter), ref
  `monthly:<YYYY-MM>`; a plan that rises mid-month is granted the difference
  under `monthly:<YYYY-MM>:<plan>`; the part a Patreon pledge pays for is
  keyed by the Patreon account, `monthly:<YYYY-MM>:patreon:<id>`, so a pledge
  is paid once a month across every account that links it (`plans.md`). The per-user monthly cap is
  the safety net over the balance, not the allowance.

The rest is the owner's, and it is a CLI first (AGENTS.md: server
maintenance is CLI tools). `python -m fullpod_server.client --base <box>
credits …`, one line per item, the note text a template in `client.py`
tested in `tests/test_client_credits.py`:

- `list [--json]` — every account: `user_id  name  plan  balance  charged/mo`.
- `show <user> [--limit N]` — that account's balance, then its ledger newest
  first: `when  reason  ±amount  ref  by`.
- `grant <user> <usd> [--reason grant|purchase|refund|adjust] [--note …]` —
  posts the row (a negative amount takes credit back) and prints
  `<user>: <reason> +$5.00 — balance $5.00`. The note is the row's `ref`.

The Admin page's People table shows the same balance with a `+` button that
prompts for the amount and the note — the same `POST /api/admin/credits/{user_id}`
the CLI posts.

## What a player sees

`/api/me` carries `credits: {balance_usd, reserved_usd, month_charged_usd,
estimates_usd}`. The lobby pill shows the balance ("$3.40 left") for
everyone but the owner, amber under one game's cost and red at zero; the
owner keeps the box-wide spend pill. Every LLM action states its cost
before it runs — "Start game · ~$0.06", "Review this game · ~$0.10" — from
`estimates_usd`, so the number has one source. The account sheet has a
Credit section: the balance, what running games hold, this month's charges,
and the ledger (`GET /api/me/credits`). A 402 says "Not enough credit" and
what the action would have cost.

## How often

A balance bounds what a person's own model calls cost, not how often they
make them. The calls a player triggers themselves — a deck's gameplan
(`POST /api/decks/{id}/gameplan`), a strengthen pass
(`POST /api/decks/{id}/strengthen`), a game review
(`POST /api/games/{id}/review`) — each count against
`FULLPOD_USER_GENERATIONS_PER_HOUR` (10) per account per hour, every kind
on its own count so a run of reviews never blocks a gameplan. Past it, a
`429` with a sentence that names the kind, which the deckbuilder and the
two sheets show as it is (`web/src/reason.ts`). The count is asked on the
miss path only and last, after the plan gate and the budget gate: a cached
answer is free and does not count, and neither does a request those gates
refuse. A game that will write a plan for an LLM seat on the player's
own deck (the game's plan, "Who pays") counts one gameplan per such seat
against its payer, asked after every other refusal of the start, so a game
that never starts spends no count. `Services.require_generation_room` is the check, over the same
in-memory sliding window the games-an-hour limit and sign-in use
(`MagicLinks.limited`, key `gen:<kind>:<user>`); a refusal bumps
`fullpod_generations_refused_total{kind}`. The owner is exempt; 0 turns it
off. Known limits: a restart forgets the count (moving the limiter into the
store is `production.md` Stage 2), and a call that fails after the check
still counted.

## Bounding us

The global daily cap stays and stays first. `GET /api/usage` and the daily
digest (`docs/app-health.md`) carry `credit_liability_usd` — the sum of the
balances still in credit, what we owe people — next to what we spent, so
the owner watches both move. An overdrawn account is not a liability: only
positive balances count.

Because the standing grants are lazy, the number lags by whatever has been
promised but not yet claimed: a pro account that has not signed in this
month has no `monthly:<YYYY-MM>` row yet, so it shows $0 in `credits list`
and the People table and counts nothing here until its next visit posts the
row. Reading a balance never posts one — only the account's own request
does — so the liability is what has been granted, not what will be.

## Payments: the seam, not the feature

A `purchase` row whose `ref` is the provider's payment id is the whole
integration surface. Subscriptions do not come through here: a paid plan is
a Patreon pledge (`patreon.md`) and its credit is the monthly grant. What is
left for a checkout is the one-time credit pack — a webhook handler that
posts a `purchase` row, after a prod host exists ("no prod deploy yet",
AGENTS.md) and the owner picks a provider. There is no provider SDK, no checkout and no price list
here: the account sheet's "Buy credits" button says there is no checkout yet
and to ask the host, which is enough to walk the flow end to end.

## Not covered

Refund policy, tax and invoices; per-feature prices that differ from cost
(that is the markup knob). Burst is bounded by count, not by spend ("How
often"): there is no dollars-an-hour cap beyond the daily ones.

## Tests

`tests/test_credits.py`: the balance is the sum of its rows and the cache
follows; liability counts only accounts in credit; a usage row charges the
account it belongs to and an anonymous one charges nobody; reserve/settle
around a game (the hold shrinks as charges land, an overrun never makes it
negative, a finished game releases it, settling twice is a no-op); the hard
multiple; the standing grants landing exactly once; and over HTTP, the 402
before a spend with nothing posted, the owner's grant, and the balance
reaching `/api/me`. `tests/test_client_credits.py` covers the CLI's
templates and its three verbs.
