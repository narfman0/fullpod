# docs/ — what Full Pod is and why

Design records for what is built (present tense; each says how it works,
the decisions behind it, and known limits). Open work is one GitHub issue
per task (rules and decisions in force: `../AGENTS.md`); the product plan
is the artifact linked from `../AGENTS.md`.

## Product design (as built)

- `decks.md` — card index, import/validation, bracket estimate,
  deckbuilder (card view, bulk edit, printings), engine-supported cards,
  the Moxfield link and the shelf as a CLI.
- `derived-data.md` — what is derived from Scryfall and the engine; the one bulk, the card data image, the printing order; lazy caches and the curated card-name tables
  checkout, the one-derivation-per-artifact rule, staleness and provenance.
- `ai-opponents.md` — pilots (LLM vs XMage CPU), gameplans, generated
  decks by bracket, precons, naming, pilot error visibility.
- `golden-decks.md` — the curated opponent registry in the repo: what a
  golden deck is, the authoring CLI that writes candidates, what CI holds
  every committed file to, how one reaches a game, Moxfield as an export.
- `llm-providers.md` — the one seam every model call goes through:
  tiers, provider selection by key, Anthropic and OpenRouter, the ledger.
- `game-runtime.md` — game creation, always-hot engine and timings,
  status/health/features, plans, smart stops / blockers / mana / undo,
  lifecycle and connection honesty.
- `board-ui.md` — lobby tabs, table ring layout, interactive board, mana
  glyphs, tap-your-own-mana, labelled yes/no questions, the card reader
  (hover / hold / right-click), keyboard shortcuts, history and replay,
  known UI gaps.
- `cost-and-usage.md` — cost levers, usage ledger, budgets, compute.
- `credits.md` — pay as you go: the balance, charging at the usage
  seam, reserve/settle around a game, grants, the payment seam.
- `plans.md` — free / supporter / pro: what is never sold, the plan an
  account has, credit (not the plan) unlocking LLM features, the monthly
  grant, a game priced per LLM seat, the ad slot and what real ads need.
- `patreon.md` — a paid plan is a Patreon pledge: linking, a pledge's worth
  by its amount, the webhook and the daily re-check, setting it up.
- `app-health.md` — structured log, owner health/metrics/alerts, engine
  watchdog, stuck detection, daily digest, problem reports: capture with
  the step and provenance, the report queue and lifecycle, the reporter
  loop.
- `api.md` — every HTTP endpoint (reports and tokens included), the game
  websocket in both directions, the headless client (`client.py --token`,
  `make smoke`), one transcript.
- `configuration.md` — every environment variable, what was removed and
  why; the env-vs-feature-flag rule.
- `soft-launch-auth.md` — accounts, magic links, passwords, personal
  access tokens, open sign-up by confirmed email, per-user budgets, admin.
- `multiplayer-pods.md` — tables, join codes, N-human driver, per-seat
  streams, disconnect grace.
- `changelog.md` — `CHANGELOG.md` per promotion, the Haiku-drafted CLI
  that curates it, `GET /api/changelog`, the lobby's "what's new" pip.
- `share-replays.md` — following people, public histories, hiding a
  game; listing vs reading kept apart.
- `game-review.md` — the after-action report: the rubric, the transcript
  (the reviewed seat's hand, never another's), the `review` tier, cache
  and cost, the Review sheet and "Show me".
- `deck-strengthen.md` — the LLM pass over a deck you own: advice, never a
  generated deck; the report shape, the validation every suggestion passes,
  the cache by (list, bracket, goal), and the Apply-one-swap sheet.
- `spectate.md` — the Spectate tab (public games live and recent), the
  one viewer that scrubs the past and plays live at the edge, the
  per-seat rule every read of a running game applies.
- `web-tests.md` — the client's test runner (vitest + jsdom): where tests
  live, mocking only `./api`, what belongs there versus the browser checks.
- `server-layout.md` — how the server is put together: services, deps,
  routers, request models, the game driver's steps, the one AI-seat rule.
- `engine.md` — the engine as built: one JVM, the seat host's socket
  protocol, `SeatPlayer` / `DecisionRenderer` / `GameHost`, the record,
  resume and undo, the pilot, the harness, the numbers, the golden games
  (recorded games replayed on every engine build).
- `engine-ui-surface.md` — XMage's client-facing API (query kinds, their
  options, every view field, `PlayerAction`) against what the seat, bridge
  and board carry: same / different / dropped / missing, with the issue
  for each gap worth closing.
- `engine-fork.md` — our XMage fork (narfman0/mage): the branch, the engine
  commits, how it is built. `engine-refresh.md` is the rebase recipe for
  the next XMage release.

## Investigations and plans

- `save-resume.md` — pause/resume by seed + recorded decisions: as built
  at the top, then the investigation, the phases and the divergence survey.
- `rearch.md` — the re-architecture decision record: what the five JVMs
  cost (measured), the `Player` surface, the options (in-process vs Rust
  vs a port), what was chosen and what it bought.
- `replay-notation.md` — what a game record is (seed + ~100 KB of
  decisions; boards recorded at stops), why boards aren't derivable without
  the engine, a game notation (FPN) as a rendering, why a four-player
  stream reached 53–92 MB (full boards per stop; zstd, not gzip), printed
  text out of the stream (#78), and boards stored as verified changesets
  with no keyframes (#76): the format, verify-on-write, the readers, the
  redaction rule, the numbers.
- `deploy-fly.md`, `hosting-options.md` — hosting design, the measured
  `fullpod-dev` numbers, promotion from `deploy/dev`, the version stamp,
  the post-deploy smoke game and the monthly cold build; prod deploy is
  deferred (see `AGENTS.md`).
- `roadmap.md` — dependency graph and owner-blocked items.
- `production.md` — what prod is: the volume becomes scratch (Postgres
  first, a games index, finished and parked games in a bucket), one box
  with its deploy path and outside monitoring, then a stateless front
  tier proxying to game hosts placed through Postgres — provider-neutral,
  Fly or GCP; the decisions that are the owner's.
- `multi-agent.md` — several agents on one repo: a worktree per task,
  land on `main` yourself, one issue per task, the owner assigns; the
  lanes that stay serial (engine, lockfiles, the dev box).

## History

- `phase0-metrics.md` — first Claude-piloted pod and the caching
  validation numbers.
- `phase1-tasks.md`, `phase1-shipped.md` — the 2026-09-14 "playable next
  time" push and the startup-regression bugs found on the way.
