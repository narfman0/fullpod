# Full Pod — TODO

Open work only. What is built and why lives in `docs/` (index:
`docs/README.md`); this file never restates it.

## Decisions in force

- **No prod deploy yet** (user decision, 2026-09-15): many days of testing
  on `fullpod-dev` first. B1–B6 in `docs/roadmap.md` stay parked; nothing
  here should assume a public host.
- Haiku pilots only; Opus drafts decks, Sonnet writes gameplans
  (`CLAUDE.md`).

## App health visibility

Goal: during the testing days the owner can tell from a phone in under 30
seconds whether the box is healthy, what is running, whether anything is
stuck, and — for every game that went wrong — pull a trace afterwards.

Have today: `/healthz` (liveness), `/api/status` (engine
ready/warming/down/off, `games_running`, features), the usage ledger with a
cache-hit regression flag, `error` events in each game's stream (pilot
`llm_error`, gave-up, card-not-found), per-game logs on disk, Fly logs.
Missing: anything per game, anything historical, anything that pages.

- **Structured server log to stdout**: one JSON line per notable event
  (`ts, level, event, game_id, seat, user, …`) — game created/ready/
  finished/aborted with timings, warm-pool spawn/take/replace, pilot
  errors, budget refusals, unhandled driver exceptions with traceback.
  Tee the pilot/bridge/observer log tails at WARN+ into it so `fly logs`
  alone tells the story. Keep the per-game files.
- **`GET /api/admin/health`** (owner): engine JVM uptime/pid/heap flags,
  warm pool state (idle observer/bridges, spawns in flight, last spawn
  time), volume disk free, per running game: id, seats, turn, age, last
  event age, waiting-on seat, pilot error counts, $ so far; last 50 server
  errors. Mark a game **stuck** when no event for `FULLPOD_STUCK_S`
  (default 300) while running; mark the pool **starved** when a game had
  to cold-spawn.
- **`GET /api/admin/metrics`**: rollups from the event streams + ledger by
  day: games started/finished/aborted/interrupted, median and p90
  time-to-first-decision, median pilot decision latency, $ per game,
  cache hit rate, LLM error rate, **invalid-action rate per model**
  (`CLAUDE.md` calls it a tracked metric; today it is not exposed).
- **Admin "Health" panel** rendering both, auto-refreshing; recent games
  with anomalies (interrupted, stuck, LLM errors, TTFD > 20 s) linked to
  their History entry and replay.
- **Watchdog**: engine JVM exit → automatic restart + a status note and a
  log line; a stuck game gets an `error` event and shows in the panel.
- **Owner alerts, cheap**: a lobby banner for the owner when the engine is
  down, the pool is starved, cache hit rate regressed, disk < 1 GB, or
  budget ≥ 80%; a daily digest (via the existing `paste`/Resend sender)
  with the metrics rollup. No paging service yet; optional
  `FULLPOD_SENTRY_DSN` hook for unhandled exceptions, dependency optional.
- **Report a problem** (in game and on History): captures game id, seat,
  the last ~50 events, the pending decision and a free-text note →
  `POST /api/reports`, stored next to the game, listed on the Admin page.
  This is how testing-day bugs get reproducible.
- Tests: health/metrics computed from fixture streams; stuck detection;
  the structured log emitted for a full fake game.

## Golden opponents: 10–20 curated decks, brackets 2–4

Goal: a full table at any of brackets 2, 3 or 4 that looks like what
people actually bring to commander night — several playstyles per
bracket, modelled on published / community archetypes — instead of
random precons or one-off LLM drafts.

- **Registry in the repo** (`server/data/golden/*.json`, versioned like
  precons): decklist (100 lines; printings optional), commander, target
  bracket, archetype tag, playstyle notes (aggression, interaction density,
  politics, speed), colours, provenance (EDHREC average / precon-upgrade /
  a named community template — decklists are data, attribute anyway), and
  a **hand-reviewed gameplan** (Sonnet draft, edited, stored with the deck
  so it never regenerates silently).
- **Coverage matrix** (target 4–6 per bracket, 12–18 total):
  - Bracket 2: precon-strength — precon + modest upgrades; e.g. tokens
    go-wide, tribal/typal, lifegain, +1/+1 counters, simple voltron,
    group hug.
  - Bracket 3: upgraded — aristocrats, spellslinger, reanimator, lands,
    artifacts/treasure, enchantress, midrange value, light stax-ish
    control; ≤3 game changers, no 2-card infinite combos.
  - Bracket 4: optimised — fast mana + tutors + a real win line: storm,
    combo-control, turbo reanimator, Thoracle-free combo, stax.
  - Across each bracket cover mono / two / three colours and at least one
    each of aggro, value, interaction-heavy, synergy/combo, political.
- **Constraints per deck**: every card XMage-implemented (`validate()`
  clean), bracket estimator agrees with the target, GC count within
  bracket, sane mana base (lands, colour sources by pip weight), no cards
  with known engine misbehaviour, commander + plan play well under Haiku
  (the plan tells it the line; the deck shouldn't hinge on tricky
  sequencing the pilot can't do).
- **Process**: pick commanders by popularity and archetype clarity →
  start from a published list or a `deck_gen` draft → assemble/validate →
  one CPU game and one Haiku game each (plays lands, casts commander, does
  its thing, wins sometimes) → edit the gameplan → commit. Track each
  golden deck's record from History to spot duds.
- **Product**: a "Golden" group at the top of the AI opponents tab;
  wizard **"Fill the table at bracket N"** picks distinct archetypes with
  colour variety (no duplicates at one table); random-by-bracket prefers
  golden over generated; "Match my bracket" default fills seats from your
  deck's estimate (carried over from the wizard follow-ups). Precons stay
  as the bracket 1–2 default.
- Gameplans pre-warmed by `make gameplans`.

## Follow-ups carried over (grouped)

**AI opponents** (`docs/ai-opponents.md`)
- Deck generation is synchronous (~2 min with Opus); make it a job with
  progress (`POST` returns a job id, lobby polls) — Fly's proxy will time
  out the request otherwise.
- Bracket 3 "feel": down-weight the top-200 EDHREC staples in the draft
  pool for more synergy, less staple soup (golden decks reduce the urgency).
- Bracket 5 is "bracket 4 + more game changers"; real cEDH needs combo
  knowledge (Commander Spellbook data) — out of scope until asked.
- Precon face commander: curate DSC/WOC/CMM (the fallback picks the backup
  commander there).
- Gameplan effect measurement: same precon matchup with/without the plan —
  turns to first engine piece, tutor hit rate, game length.
- Bracket estimates are recomputed only by hand; add a version and
  recompute on load when the rules change.
- "Coach" panel reusing the gameplan generator for the human's own deck.

**Game runtime** (`docs/game-runtime.md`)
- `WarmPool(size=2)` once two people start games within ~15 s of each
  other regularly (tables).
- Engine boot on Fly is ~4× slower than the dev box (≈60 s to ready after
  a cold wake); profile the JVM start / card DB load in the container.
- Spectator link for tables (read-only stream).
- Plan tiers with their own budget caps; self-serve upgrade / payment —
  not before launch.

**Client** (`docs/board-ui.md`)
- Continuous board updates (today only on the human's priority windows).
- Animations / motion; attack animations toward the targeted seat.
- Landscape phones: ring on the left/right edges.
- Ability picker as a tap-menu on the card.
- Per-controller printing lookup (opponent's copy of your card shows your
  art).
- Shareable replay links (needs hosting + identity).

**Engine** (`docs/engine-fork.md`)
- Upstream: #1544 engine bump open; reopen #1545 (mana chooser) and #1546
  (rollback) rebased once it lands.
- Consider XMage as a pinned upstream tag + patch series instead of a
  vendored copy; refresh on each XMage release (~monthly).
- Game-scoped RNG (prerequisite for seed-based save/resume,
  `docs/save-resume.md`); then save/resume route B.

**Launch** (`docs/roadmap.md`, `docs/soft-launch-auth.md`) — parked until
the testing days are done: prod deploy + secrets, machine size, domain,
Resend sender, invite list.
