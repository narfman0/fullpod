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

## Complete the API: host and play a game with no browser

Goal: everything the web client can do is doable from `curl` / a small
Python client, so a feature can be exercised (and scripted, and
regression-tested) without tapping through the UI. Test-first: the API
drives the tests; the client is just one consumer.

Today: HTTP covers auth, decks, cards, AI decks, tables, game creation,
events and history — but **playing** is websocket-only (`/ws/games/{id}`:
`decision`, `stops`, `undo`, `ping`, the `seat` hello, `decision.waiting`
markers) and tables push over `/ws/tables/{code}`. There is no way to
answer a decision over HTTP, no polling for "what does the game want from
me now", and the websocket protocol is documented only in `api.ts`.

- **Play over HTTP** (websocket stays for the live client):
  - `GET /api/games/{id}/events?since=<seq>&wait=<s>` — long-poll for new
    events (already serves the stream; add `since` + a bounded wait).
  - `GET /api/games/{id}/pending` — the caller's pending decision (message,
    options with ids/refs/kinds, request id) or `{"waiting_on": seat}`.
  - `POST /api/games/{id}/decision {request_id, choice}` — same validation
    and routing as the websocket message; 409 if it is no longer pending.
  - `POST /api/games/{id}/stops {full_control}` and
    `POST /api/games/{id}/undo {turns}`.
  - `GET /api/games/{id}` — summary: seats, labels, your seat, status,
    turn, last seq.
- **Tables over HTTP**: they already are; add `GET /api/tables/{code}`
  `?wait=` long-poll so a script can wait for "everyone ready" / "playing".
- **Everything else the client does that has no endpoint**: audit
  `web/src/api.ts` + the websocket handlers against `app.py`; anything the
  client computes from the stream that a script would need (my seat,
  legal options for a decision, board summary) gets an endpoint or a
  documented event.
- **Auth for scripts**: with `open_signin` on, `POST /api/auth/request`
  already returns the session cookie; document it. Long-lived personal
  tokens (`Authorization: Bearer`) only if cookies prove annoying.
- **Docs**: FastAPI's OpenAPI at `/docs` is on — make it accurate (models
  for the decision/option shapes, tags per area) and write
  `docs/api.md`: the websocket protocol and an end-to-end "host a table,
  seat a CPU, play to turn 3" transcript in curl.
- **Client library + smoke**: `server/src/fullpod_server/client.py` (or a
  tiny `fullpod` CLI): sign in, create game, loop `pending → decision`
  with a policy (first option / pass / random legal), until turn N; used
  by an end-to-end smoke test against a live engine (`make smoke`) and by
  the golden-opponents validation (play each deck once, unattended).
- Tests: HTTP play against the scripted driver mirrors every websocket
  test (decision, stops, undo, disconnect grace by not polling).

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
