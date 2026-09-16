# Cost, usage and budgets — design (as built, 2026-09-15)

API spend, not compute, is the cost of this product. This doc records how
spend is measured and bounded; `phase0-metrics.md` has the caching
validation numbers. Code: `usage.py`, budgets in `auth.py` / `deps.py` (`check_budget`).

## Levers (in order of effect)

1. Haiku-only pilots; Sonnet/Opus only for one-time cached generation
   (gameplans, deck drafts).
2. Prompt caching: gameplan + rules in the stable prefix, true-tail cache
   breakpoints. Validated at 88% hit / 72% saving on a 1v1
   (`phase0-metrics.md`); a short 1v1 ≈ $0.06 (29 Haiku calls, ~95% hits).
3. Smart stops and server-side auto-pass of empty priority windows: fewer
   decisions reach any pilot.
4. Warm-pool reuse of bridge JVMs (compute, not tokens, but it is what
   makes "one game = one machine-minute" true).
5. Free plan = XMage's own AI: $0 per game.

## Ledger

Every LLM call appends to the usage ledger (`usage.jsonl` / the SQLite
store): kind (pilot / gameplan / draft), model, tokens (input, cache read,
cache write, output), a USD estimate at Anthropic first-party rates
(cache read 0.1×, write 1.25×), user, `game_id`, seat. Pilot usage comes
from the pilot's llm log tail (cache writes aren't broken out there, so
they're priced as input — a slight over-estimate). AI seats' spend is
charged to the human who started the game.

`GET /api/usage`: today / month / total, by kind, by user, plus a rolling
`cache_hit_rate` and `cache_warning` (≥20 recent calls and hit rate <
60% — the regression detector for the caching patches). The lobby pill
shows "today $x.xx", turns amber at 80% of budget.

## Budgets

- Global: `FULLPOD_DAILY_BUDGET_USD` — new LLM games and generation return
  402 once today's spend reaches it; running games finish.
- Per user: `FULLPOD_USER_DAILY_BUDGET_USD` (default 2) and
  `FULLPOD_USER_MONTHLY_BUDGET_USD` (20); 402 for LLM games / generation
  only; the owner is uncapped. One cap for all pro users today.
- Plans (`game-runtime.md`): free accounts cannot spend at all.

## Compute

One machine runs uvicorn + the engine JVM + the warm pool + per-game
processes; size it from the pool config (observer ~1.5 GB heap, bridges
~0.5 GB each, pilots) rather than CPU. Fly auto-stop makes an idle box
~$0; an always-on 4–8 GB shared-cpu machine is ~$22–43/month
(`deploy-fly.md`, `hosting-options.md`). Card images and mana symbols are
Scryfall hotlinks (no bandwidth cost to us); the client is ~160 kB.
