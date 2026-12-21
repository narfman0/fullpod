# Cost, usage and budgets — design (as built, 2026-09-15)

API spend, not compute, is the cost of this product. This doc records how
spend is measured and bounded; `phase0-metrics.md` has the caching
validation numbers, and `credits.md` what we charge people for it. Code:
`usage.py`, budgets in `auth.py` / `deps.py` (`check_budget`).

## Levers (in order of effect)

1. Haiku-only pilots; Sonnet/Opus only for one-time cached generation
   (gameplans, deck drafts).
2. Prompt caching: gameplan + rules in the stable prefix, true-tail cache
   breakpoints. Validated at 88% hit / 72% saving on a 1v1
   (`phase0-metrics.md`); a short 1v1 ≈ $0.06 (29 Haiku calls, ~95% hits).
3. Smart stops and server-side auto-pass of empty priority windows: fewer
   decisions reach any pilot.
4. One engine JVM for every game (compute, not tokens: a game costs tens
   of MB and starts in under a second).
5. Free plan = XMage's own AI: $0 per game.

## Ledger

Every LLM call appends to the usage ledger (`usage.jsonl` / the SQLite
store): kind (pilot / gameplan / draft / changelog / review), model, tokens (input, cache read,
cache write, output), a USD estimate at Anthropic first-party rates
(cache read 0.1×, write 1.25×), user, `game_id`, seat. Pilot usage is
recorded per call by `pilot.py` (cache reads and writes broken out). AI seats' spend is
charged to the human who started the game.

`GET /api/usage` (the owner's alone — it names everyone's spend):
today / month / total, by kind, by user, by provider. The owner's lobby
pill shows "today $x.xx", turns amber at 80% of budget; every other
account sees its own balance from `/api/me` instead. There
is no cache-hit rate (there was one until 2026-09-20): the models we run
are too small for prompt caching to move the bill, so the number was
noise and its regression alert a false alarm. The ledger still records
cache reads and writes per row because they price the call.

**Rollups.** The log is never pruned, so nothing a request or a pilot
decision does reads it whole (#132). `UsageLedger.record` adds each row to
three running totals in the `usage_rollups` collection, under the ledger's
lock: `month:<YYYY-MM>` (the box: the month's USD and each UTC day's),
`user:<id>:<YYYY-MM>` (one account, the same) and `game:<id>` (one game).
The budget checks (`budget`, `over_budget`, `user_summary`) read one rollup;
History prices a page by asking for that page's games only
(`game_spend`, one filtered read in the page's thread). The first boot
after the rollups shipped folds the whole log in once (`ensure_rollups`,
marked by the `built` document); a store copied or restored keeps both.
Only the owner's reports read the log whole: `GET /api/usage`, the health
page and the digest, each in a thread. The increments are a read and a
write under a process lock, so two processes recording at once (the box
and a CLI on the same database) can drop one; the owner's `summary` reads
the rows and is exact.

## Budgets

Credits are the allowance, caps are the safety net (`credits.md`).

- Global: `FULLPOD_DAILY_BUDGET_USD` — the box's own ceiling, checked
  first, because no balance lets anyone spend past it. New LLM games and
  generation return 402 once today's spend reaches it; running games finish.
- Per account: the **balance** (`credits.md`) is what a person may spend —
  a paid plan is granted its monthly credit (`plans.md`: 5 for pro, 1 for supporter), the
  owner grants more by hand, and `check_budget` refuses what the balance
  minus its running games' reservations cannot cover (402, saying what the
  action would have cost). Every usage row with an account behind it posts a
  matching `charge`; `GET /api/usage` carries the outstanding balances as
  `credit_liability_usd`.
- Per user, as a net over the balance: `FULLPOD_USER_DAILY_BUDGET_USD`
  (default 2) and `FULLPOD_USER_MONTHLY_BUDGET_USD` (20) still 402 an
  account whose charges run away inside its balance; the owner is uncapped
  by both.
- Plans (`plans.md`): a free account spends only credit it has been given;
  with none it cannot spend at all.

## Compute

One machine runs uvicorn + the one engine JVM; size it from the JVM's
heap ceiling (`FULLPOD_JVM_HEAP_SEAT`, 1.5 GB on the 4 GB dev box since 2026-09-18) rather
than CPU. Fly auto-stop makes an idle box
~$0; an always-on 4–8 GB shared-cpu machine is ~$22–43/month
(`deploy-fly.md`, `hosting-options.md`). Card images and mana symbols are
Scryfall hotlinks (no bandwidth cost to us); the client is ~160 kB.
