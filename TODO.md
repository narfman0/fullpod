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

## Generic LLM provider (Anthropic first)

Goal: "is an LLM available?" means "is any configured provider available",
not "is `ANTHROPIC_API_KEY` set". Switching providers should be a config
change, not a code change — this is likely to happen soon.

Today: `features.anthropic_api_key()` is the LLM switch; `gameplan.py` and
`deck_gen.py` construct `anthropic.Anthropic` directly; the driver hard-codes
`--model claude-haiku-4-5 --provider anthropic` for pilots; pricing in
`usage.py` is an Anthropic rate table. The pilot (mage-bench) already has a
provider notion (`llm_cost.py`: anthropic / openai / openrouter / gemini,
each with its key env var and base URL; the native Anthropic adapter is
ours, the rest go through the OpenAI-compatible client).

- `server/src/fullpod_server/llm/`: a `Provider` interface — `name`,
  `available()` (key present), `complete(system, user, *, model, max_tokens,
  timeout) -> text + usage`, `price(model, usage) -> usd`, `pilot_args(tier)
  -> ["--provider", …, "--model", …]`, and the key/env it passes to pilot
  subprocesses. `AnthropicProvider` is the first implementation (moves the
  SDK calls out of gameplan/deck_gen, keeps prompt-cache breakpoints).
- Model **tiers** instead of model names in product code: `pilot`,
  `gameplan`, `draft` — each provider maps a tier to a default model;
  `FULLPOD_<TIER>_MODEL` overrides (today's `FULLPOD_GAMEPLAN_MODEL` /
  `FULLPOD_DRAFT_MODEL` keep working).
- Resolution: `llm.providers()` = every provider whose key resolves (env,
  or the dev `.env`); `llm.enabled()` = any; `FULLPOD_LLM_PROVIDER` picks
  one when several are configured (default: first available, Anthropic
  first). `features.llm_enabled()` delegates to it; `anthropic_api_key()`
  goes away.
- Ledger: `usage.record(provider, model, …)`; pricing per provider (the
  Anthropic table today; OpenRouter can fetch prices, the pilot already
  does). `/api/usage` and Admin show the provider.
- Pilots: `xmage_game` asks the provider for its args and env instead of
  the literal Anthropic ones; a second provider (OpenRouter is the cheapest
  to add — same OpenAI-compatible client in the pilot) proves the seam
  before it is needed.
- Tests: a fake provider; provider selection; the LLM-off path unchanged
  when no provider has a key.

## Drive a game without a browser: client library, smoke test, API doc

Goal: exercise features by script — host a game, seat opponents, play to
turn N unattended — so a feature can be tested and regression-tested
without tapping through the UI, and so golden decks can be validated in
bulk.

Decision (2026-09-15): no HTTP mirror of the play actions. The websocket
(`/ws/games/{id}`: `decision`, `stops`, `undo`, `ping`; the `seat` hello
and `decision.waiting` markers) already carries everything the client
can do; a script speaks it directly. The value is in the client, the
smoke test and the doc, not in new endpoints.

- **`fullpod_server/client.py`** (importable + a tiny CLI): sign in
  (`open_signin` on → `POST /api/auth/request` returns the cookie),
  create a game or host a table, connect the websocket, loop on
  `decision.requested` for my seat with a pluggable policy (pass / first
  option / random legal / scripted list), stop at turn N or game end;
  returns the event stream. Handles reconnect with `?since=`.
- **`make smoke`**: end-to-end against a live engine — CPU game reaches
  turn 3 in < N s with no `error` events; run on every engine pin bump.
  Golden-opponents validation reuses it (each deck: one game, unattended).
- **`docs/api.md`**: every HTTP endpoint by area, the websocket message
  shapes (both directions), and one transcript: host a table, seat a CPU,
  play to turn 3.
- Two small server gaps: `GET /api/games/{id}` (seats, labels, my seat,
  status, turn, last seq — today derived client-side from the stream) and
  `?since=<seq>` on `GET /api/games/{id}/events` for cheap resume.

## Share replays: follow people, public game history

Goal: a finished game is something you can show someone. Users can follow
each other; following someone shows their game history and lets you open
their replays. History is public by default and can be made private.

- **Visibility per account**: `history_visibility: public | private`
  (default public), on the account bar / a small settings sheet; plus a
  per-game override (hide one game). Private = only the participants and
  the owner see it. Nothing changes for what the ledger records.
- **Follow**: `POST/DELETE /api/users/{id}/follow`; a "People" tab (or a
  section of History) listing who you follow with their recent games; find
  people by display name or by the seat labels in games you played
  together ("follow" next to a name in History/Replay). No approval step —
  following is a bookmark, and privacy is the account's setting.
- **Replay links**: `GET /api/games/{id}/events` already serves finished
  games; make the client route `#replay/<game_id>` shareable — it works for
  anyone signed in who may see that game (participant, follower of a
  public-history participant, or owner). Later, an optional unlisted
  token link for people outside the app (`?share=<token>`, revocable) —
  decide when there is a host with strangers on it.
- **History for others**: `GET /api/users/{id}/games` honouring visibility;
  reuse `history.py` summaries; the replay viewer's POV selector defaults
  to that person's seat.
- Data: `follows` collection (`{follower, followee, created}`), a
  `history_visibility` field on users, `hidden: true` on a game summary.
- Tests: visibility matrix (participant / follower / stranger / owner ×
  public / private / hidden); follow/unfollow idempotence.
- Out of scope: comments, likes, notifications, public (signed-out) pages.

## Code health

Landed 2026-09-15 (so it isn't proposed again): ruff lint + formatter
config in `server/pyproject.toml`, CI on every push
(`.github/workflows/ci.yml` — server job on Python 3.12 like the image,
client job type-checks), and a hermetic suite (precons come from
`server/tests/data/mage-root`, so no engine checkout is needed). `make
check` runs exactly what CI runs. Everything below is unstarted.

- **Two AI-deck resolvers that disagree** — a real bug, and it sits on the
  path a guest uses. `POST /api/games` (`app.py:655-680`) 404s on a missing
  precon or AI deck and generates a deck when a bracket is empty;
  `POST /api/tables/{code}/start` (`app.py:874-888`) silently falls back to
  `None` — a random precon — in all three cases. Pick bracket 4 at a table
  with nothing cached and your opponent quietly becomes a random precon,
  with nothing in the UI saying so. Fix: one
  `_resolve_ai_deck(spec, *, rng, strict)` used by both, plus a test that
  pins the two paths to the same behaviour.
- `create_app()` is 983 lines holding 49 routes as closures over shared
  locals (`app.py` is 1046 lines). Nothing is importable or testable in
  isolation, and it grows with every feature. Split into `APIRouter`
  modules by domain (auth/admin, cards, decks, games, tables), with
  dependencies replacing closure capture.
- `XmageGame._run` is 287 lines (`xmage_game.py`): warm-pool acquisition,
  seat assembly, deck picking, gameplans, observer spawn, join, loops — all
  inline. Carve out `_take_warm_processes()` / `_assemble_seats()` /
  `_start_observer_and_join()`. It is the hardest code in the repo to
  change safely and the likeliest place a bug lands during play.
- No request models: 15 routes take `payload: dict` / `config: dict` and
  there is no pydantic anywhere. Validation is hand-rolled asserts turned
  into 400s, and the empty OpenAPI schema is why `web/src/types.ts` is
  maintained by hand in parallel with the server. Start with the
  state-changing routes (game creation, deck save, table ops).
- LLM-permission policy lives in three shapes: the `flags.py` feature flag,
  `_require_llm` at seat-add time, and the `cpu` coercion inside both
  resolvers above. Fold into one rule when those merge.
- Smaller: two identity idioms in `app.py` (`Depends(identity)` 25×,
  `_identity_from_cookies` 6× — standardise on the dependency);
  `web/src/api.ts` repeats method/headers/`JSON.stringify` across 35 fetch
  calls (one `post()` helper); no Scryfall attribution line in the lobby
  footer, which `docs/deploy-fly.md` §2 asks for.

## Derived data has no pre-process stage

Nine artifacts are derived from four upstreams (Scryfall bulk, the engine
checkout's Java sources, the Anthropic API, the engine's own H2 import),
and each invented its own trigger, location and staleness rule: card index
(SQLite, mtime + `PRAGMA user_version`), engine-implemented names (text
file, mtime + header version), flavor-name aliases (checked-in JSON, no
freshness signal at all), printings (document store, 7-day TTL), gameplans
(store, hashed by decklist), AI decks (store, kept forever), precons
(parsed per process, in-memory), the JVM classpath (`~/.fullpod/classpath`),
the engine H2 card DB (built into the image by `prewarm.py`). Nothing
records where an artifact came from or when, so nothing can answer "is this
stale?" or "which oracle file produced this?".

- **Live prod bug, found while writing this**: `Dockerfile:41` reimplements
  `xmage_cards.implemented_cards()` as a shell grep, and it has drifted.
  The regex can't handle Java's escaped quotes, so the image's card list is
  missing six real cards — `Henzie "Toolbox" Torre`, `Kongming, "Sleeping
  Dragon"`, `Pang Tong, "Young Phoenix"`, `Miles "Tails" Prower`, `"Name
  Sticker" Goblin`, `"Ach! Hans, Run!"` — and carries five truncated
  entries (`Henzie \`). A deployed box refuses any deck containing one with
  422 "The game engine doesn't have … Swap them out", for cards XMage
  implements fine. It also skips the hidden-mutate subtraction (a no-op at
  the current pin, not at the next one). Fix by calling the Python, not by
  patching the grep — the duplication is the bug.
- **Staleness rules that outrank each other wrongly**: `CardIndex.
  _needs_rebuild` (`card_data.py:128`) returns False when the oracle file
  is gone *before* it checks the schema version, which is correct for prod
  (the image deletes the bulk) but means a schema bump against a seeded DB
  silently yields a DB without the new table — `get()` then raises
  `no such table: aliases` instead of returning None. Today the `COPY
  server/src` layer busts the Docker cache so it can't happen; that is luck,
  not design. Decide: version the seed artifact and fail loudly on
  mismatch, or make readers degrade.
- **No provenance**: write a small manifest next to each artifact (source
  URL/path, source mtime or bulk id, generator version, row count, built
  at) and surface it on `/api/status` or the admin health panel. It is also
  what tells us when `flavor_names.json` (554 aliases, 544 of which resolve
  against the current oracle file) has fallen behind a new Universes Beyond
  set — right now nothing would ever say so.
- **One entry point**: `python -m fullpod_server.preprocess [--force]
  [artifact...]` that builds every derived artifact, used by the Dockerfile,
  by `make`, and by a CI freshness check. Each artifact declares upstream,
  output, version and a `stale()` rule; the seedable ones (card index,
  engine names) run at image build, the lazy ones (printings, gameplans)
  keep their runtime path but register the same metadata.
- Cheap first step, no new abstraction: delete the Dockerfile grep, call
  `implemented_cards()`, and add a test that the two derivations agree.

## Open source: how much of this can go public

Investigate, then decide — nothing here is committed to. The repo is
private today (`gh repo view`: PRIVATE, no license) and the engine half is
already public and MIT (`narfman0/mage-bench`, forked from XMage, both MIT),
so the question is only about `server/`, `web/`, `docs/` and the checked-in
data.

What a scrub would have to cover, in rising order of difficulty:

- **Mechanical**: 27 tracked lines carry personal or deployment identifiers
  (`narfman0@gmail`, `/home/narfman0`, `~/workspace/mtg` paths baked into
  `card_data.py`, `fullpod-dev`, the private `claude.ai/code/artifact` plan
  link in `CLAUDE.md`). 85 commits, and a scan for `sk-ant-`, `re_`,
  `FlyV1` and PEM headers across every blob in `--all` is clean, so no
  history rewrite is needed — but re-scan before flipping the switch, and
  rotate the cookie/magic-link secrets regardless.
- **Third-party IP in checked-in data** — the real question, and the reason
  to be careful rather than fast. `data/flavor_names.json` is 554 Universes
  Beyond flavor names: 342 Secret Lair, plus Final Fantasy, Lord of the
  Rings, Avatar, Marvel, Fallout, Warhammer. Card *names* are the "card data
  free" side of the bright lines (`CLAUDE.md` §legal), but this file is a
  curated compilation of other companies' trademarks — Disney, Paramount,
  Games Workshop, Square Enix, Sega — which is a different posture from
  shipping a script that fetches them. Same class, smaller: the curated
  tables in `brackets.py` (mass land denial, extra turns), `deck_gen.py`
  (`FAST_MANA`), `precons.py` (`KNOWN_COMMANDERS`, 22 WotC product names).
  Safest shape: ship the *generators*, not the *generated* — a public repo
  whose build step fetches from Scryfall, and a `.gitignore`d data dir. That
  also fixes the provenance gap above, so the two tasks want doing together.
- **Branding**: the bright lines forbid "MTG"/"Magic" in branding, and the
  GitHub description today is "Rules-enforced MTG Commander vs AI
  opponents". A public repo is branding. Decide the public name first.

Pushback, because the case against is stronger than it looks:

- **Timing is wrong.** "No prod deploy yet" is a decision in force; the
  product has never been launched. Publishing first fixes the legal surface
  and the name before either is decided, and invites a fork of something
  that doesn't work end to end yet. Nothing about being public helps the
  testing days.
- **Splitting costs more than it returns.** One pinned external checkout
  (`engine/mage-bench.pin`) already needs a documented refresh recipe
  (`docs/engine-refresh.md`) and a per-change push-to-fork ritual. Two or
  three repos means two or three pins, cross-repo CI, and a version matrix
  for a one-person project. If anything goes public it should be one repo,
  not a split — and the natural split (engine vs product) already exists.
- **The prompts are the asset.** The gameplan and draft prompts are where
  the Opus/Sonnet money goes. Publishing them is the one irreversible give.
- **Deploy config should stay private either way**: `fly.toml`,
  `fly.dev.toml`, `docs/deploy-fly.md` name the machine, volumes and sizing.

Most defensible outcome, if the answer is yes: one public repo (server +
web + docs, MIT), generated data excluded and fetched at build, deploy
config and the plan link kept out, decided *after* launch and after the
name. Cheapest useful step meanwhile: keep upstreaming the bridge fixes to
mage-bench, which is already public and is where the reusable work is.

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
