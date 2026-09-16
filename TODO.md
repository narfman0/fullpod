# Full Pod — TODO

Open work only. What is built and why lives in `docs/` (index:
`docs/README.md`); this file never restates it.

## Decisions in force

- **No prod deploy yet** (user decision, 2026-09-15): many days of testing
  on `fullpod-dev` first. B1–B6 in `docs/roadmap.md` stay parked; nothing
  here should assume a public host.
- Haiku pilots only; Opus drafts decks, Sonnet writes gameplans
  (`CLAUDE.md`).
- **Deck generation is not a player-facing feature** (user decision,
  2026-09-16): decks reach a game only via the registry; `deck_gen` is a
  local authoring CLI whose output is reviewed and committed. Details
  under Golden opponents → "Authoring pipeline".

## Feedback queue: the app keeps reports; something else works them

Prompted 2026-09-16 by the Tireless Provisioner report (below, under
Client). The loop today: a friend describes the bug in chat → the owner
files it as a TODO → an agent works it → the owner may test → it ships. The
owner is a relay in every step and the only step that needs them is the
approval. "I would have to slow down to file a bug."

**Decision (user, 2026-09-16): decouple.** The app's whole job is to keep
the report and the game state and expose them well; it never triages,
diagnoses, opens branches or deploys. Triage and remediation are a separate
consumer — an agent workflow with its own repo/runner/budget — that works
off the app's queue through the API and reports status back through it.
The seam is the API; if the consumer is replaced or switched off, nothing
in the app changes. So this TODO is mostly the app side, and the consumer
is specified only by what it needs from the seam.

What exists (`docs/app-health.md` Report a problem): "Report" on the board
header and History rows → `POST /api/reports {game_id, seat?, note}` via
`window.prompt`; the server attaches the last 50 events and the pending
decisions; stored as `<game_dir>/reports/<id>.json` on the Fly volume
(deleted with the game's logs); listed in the Admin Health panel. Nothing
tracks state, nothing can be worked from outside, the reporter never hears
back.

### App: capture

- **Step, not just game.** The report records the event cursor the client
  was showing (`event_index`), the pending `request_id` and its `kind`, the
  turn/phase, and the reporter's seat. The replay already exists; the deep
  link `#replay/<game_id>?at=<event_index>` (new: `at` → the viewer opens
  scrubbed to that step, POV = the reporter's seat) is what every reader
  opens first. Keep the 50-event / pending-decision attachment for live
  games.
- **A sheet instead of `window.prompt`**: what happened / what you
  expected, a category chip (*rules wrong* · *couldn't do it in the UI* ·
  *opponent played badly* · *game stuck/crashed* · *idea*), and the cards
  involved (tap to add from the board, prefilled from the pending
  decision's option refs). Cheap extras from the App-health follow-ups:
  console tail, optional screenshot. From the lobby with no game: an
  *idea*, same queue.
- **Reports outlive the game's logs**: `reports/<id>.json` at the data
  root with a copy of the events window and the game's provenance (seed,
  config, decklists — what a resume needs), not under `<game_dir>`.
  Sweep keeps them until closed + N days.

### App: the queue API (the seam)

A report is a record with a lifecycle the app stores but does not drive:
`state ∈ new · triaged · approved · in_progress · on_dev · fixed ·
not_a_bug · duplicate`, plus free `labels`, an `external_ref` (the
consumer's issue/PR URL) and a `notes[]` log (author, time, markdown —
the TL;DR, "test this", "not a bug because…"). Everything below is
token-authenticated (`Auth: personal access tokens` TODO becomes a
prerequisite — the consumer is a headless client) and owner-scoped except
where noted.

- `GET /api/reports?state=new` — the work queue, oldest first; each item
  carries the full capture (note, category, cards, step, seat, events
  window, pending decision, game provenance, reporter display name — never
  email) so a consumer needs no second call to decide.
- `GET /api/reports/{id}` · `PATCH /api/reports/{id} {state?, labels?,
  external_ref?}` · `POST /api/reports/{id}/notes {text}` — the consumer
  writes its TL;DR and status here; the app never interprets the text.
  State transitions are validated (no `fixed` from `new`), timestamped,
  and logged (`report.state` in the structured log).
- **Approval is an app action**: `POST /api/reports/{id}/approve {ship:
  bool}` (owner) → `approved` with `ship` on the record. The consumer
  polls or is notified; the owner approves from a phone on the Admin
  row, which shows the consumer's latest note (the TL;DR) inline.
- Evidence the consumer will want and the app already has: `GET
  /api/games/{id}/events` (full replay), `GET /api/games/{id}` provenance
  (seed/config/decklists for a resume-based reproduction,
  `docs/save-resume.md`), `GET /api/cards?name=` oracle text, and
  `/api/status` with the deployed SHA (Deploy-drift TODO — the consumer
  must be able to tell whether its fix is on the box).
- **Reporter loop**: `GET /api/reports/mine` → History rows and a "Your
  reports" list show the state in plain words; `POST
  /api/reports/{id}/verify {worked: bool, note?}` from the app reopens
  (`new`, with a fresh capture attached) or closes (`fixed`). Email on
  `on_dev` and `fixed` with the consumer's "test this" note (Resend is
  live).
- Optional outbound hook: `FULLPOD_REPORT_WEBHOOK` POSTs each
  state change (so a consumer can be event-driven instead of polling);
  off by default, polling is enough for one owner.
- Admin Health panel: reports table gains state, labels, the latest note,
  Approve / Approve+ship / Not a bug buttons, and the replay-at-step link.

### Consumer: what it is, kept out of the app

Not in this repo's product code. Sketch, so the seam above is known to be
sufficient: a workflow (claude-code-action on a schedule or on the
webhook, or a `schedule` routine) that pulls `state=new`, reads the replay
at the step, the cards' oracle text, their XMage implementations in the
fork, the bridge/server/client, and the Comprehensive Rules (fetched, not
committed), and writes one note in a fixed phone-readable shape — what
happened · what should have happened (rules/oracle cite) · where
(engine card / bridge / server / client / pilot / not a bug / duplicate)
· proposed fix · how to test · tier — then sets `triaged`. On `approved`
it branches, fixes, tests (a replay-based regression test from the seed +
recorded decisions is the ideal), opens a PR, and only with `ship` pushes
to `deploy/dev`, sets `on_dev` with a "test this" note. Engine-tier fixes
stop at fork commit + pin until CI has an engine runner. Its guardrails
(budget per report/day, one run per transition, report text and events
are untrusted input, never touch `main`) are its own, not the app's.

### Order

1. Capture (step cursor, sheet, `?at=`, reports outlive logs) — useful
   alone, and the input to everything else.
2. Report lifecycle + the queue API + Admin buttons + reporter status.
   Needs personal access tokens. Test with `client.py` acting as a fake
   consumer.
3. Reporter loop (verify, email).
4. Then, separately, the consumer — starting by running it by hand against
   the backlog (Provisioner, the scroll bug) to calibrate the TL;DR shape.

## Dev box autostop kills a game the moment the phone sleeps

Found 2026-09-16 (`docs/game-runtime.md` Disconnect grace). A solo game
pauses while the phone is away, but a paused game holds no connection, so
Fly's proxy sees "excess capacity" and stops the machine within minutes;
the JVM engine dies with it and the phone wakes into a fresh process that
has never heard of the game. The client-side symptom (retrying forever)
is fixed; the game loss is an infra decision:

- **Now largely moot**: a resumable solo game survives an autostop —
  after the restart History shows it paused with Resume (`docs/save-
  resume.md`). What is still lost is the *running* session's live state
  between the last recorded decision and the stop (nothing: decisions are
  recorded as they happen) and the wait for the box to boot. Keep
  `min_machines_running = 0` unless boot time itself becomes the complaint.
- **`min_machines_running = 1` on `fullpod-dev`** — the box just stays up;
  costs the idle hours.
- **Keepalive through the proxy while games run**: the server holds one
  connection to its own public hostname whenever `games_running > 0`, so
  the proxy never sees zero traffic during a game and idle still costs $0.
  Deterministic, ~30 lines, but it is a hack around a scheduling policy.
- **`auto_stop_machines = "suspend"`** would carry the JVMs through, but
  Fly discourages it above 2 GB (this box is 8 GB) and the resumed engine
  would find its LLM/HTTP sockets dead.
- Longer term, seed-based save/resume (`docs/save-resume.md`) makes a
  restart survivable regardless of the policy.

## Pause and resume a game (seed-based, route B)

Investigated 2026-09-16 — design and findings in `docs/save-resume.md`
("engine-side replay feeder"). Why it matters beyond restarts: pause a game
and pick it up tomorrow, several games parked per person, and Fly's
autostop becomes harmless. Phases, in order; each is a commit:

1. ~~Seed every game and record provenance~~ — landed 2026-09-16.
2. ~~`ReplayFeederCollector` + bridge hold~~ — landed 2026-09-16 (fork).
3. ~~`POST /api/games/{id}/resume`~~ — landed 2026-09-16.
4. ~~Park instead of abandon~~ — landed 2026-09-16 (Pause button, solo
   abandon parks when resumable).
5. ~~Tables: rebuild every human seat on resume~~ — landed 2026-09-16.
6. ~~Measure divergence in real games; a resume golden in the fork~~ —
   landed 2026-09-16 (`docs/save-resume.md` phase 6: the survey, the
   bridge-hold bug it found, `resumed`/`diverged` in Health and the digest).
   Keep an eye on the Health column; `server/tests/e2e/resume_survey.py`
   re-runs the survey.
7. Later: game-scoped RNG in the engine so concurrent games are resumable
   too (`docs/engine-fork.md` RNG note).

Not resumable by this route, ever: games with an XMage CPU seat (its
choices aren't query events and its search is time-bounded).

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

### Authoring pipeline: generation leaves the user path

Decision (user, 2026-09-16): deck generation is **not** exposed to players.
The registry is the only way a deck reaches a game; `deck_gen` becomes a
local authoring tool whose output is reviewed and committed. This deletes
the "generation is a ~2 min synchronous request" problem (Fly's proxy would
time it out) rather than building a job queue around it, and takes an
unbounded Opus spend out of a user-triggered path.

- **Repo is the source of truth.** A golden deck is decklist **+**
  hand-reviewed gameplan keyed to the decklist hash, plus bracket,
  archetype, notes and provenance. Anything that carries only the decklist
  is an input, never the record.
- **Generate by CLI, not by panel**: `python -m fullpod_server.deck_gen
  --commander X --bracket N` writes a candidate into `server/data/golden/`;
  you review, edit the gameplan, commit. Same shape as `preprocess.py` /
  `make data`. One operator, rarely, and the output has to land in git — a
  panel on Fly would write to a volume and need hand-copying back.
- **Not a build/predeploy step.** Opus drafting is non-deterministic and
  costs money: generating at image build would produce different decks on
  every cold build. Committed artifacts, not build outputs — consistent
  with `derived-data.md`'s one-derivation-per-artifact rule.
- **CI validates instead** (cheap, deterministic, catches rot): every card
  XMage-implemented, bracket estimator still agrees with the target, GC
  count within bracket, gameplan present and its decklist hash current.
- **Moxfield as an optional authoring surface, not a sync.** Verified
  2026-09-16: `api2.moxfield.com` returns Cloudflare 403 — programmatic
  access needs a partner agreement and scraping is against ToS, so there is
  no automated sync to build. The half that already works is the export:
  `decks.py` parses Moxfield `.txt` including `(SET) NUM` printings, so the
  workflow is edit in a Moxfield folder → export `.txt` by hand into
  `server/data/golden/` → `make` validates and attaches the gameplan.
  One-way and manual on purpose: if a list drifts upstream without its
  gameplan being re-reviewed, the plan describes a deck that no longer
  exists, which is worse for a Haiku pilot than no plan at all.
- **Admin panel earns its place on the read side**: each golden deck's
  win/loss record from History, to spot duds (already wanted above).
  Generation stays a CLI.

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

## Auth: personal access tokens for headless/API use

Passwords landed 2026-09-15 (`docs/soft-launch-auth.md`) — browser
sign-in no longer needs the inbox. Still open: scripts and CI shouldn't
use a password (or a browser cookie) — the standard is a token.

- Signed-in `POST /api/auth/tokens {label}` → a long-lived token shown
  once, stored hashed next to the magic-link tokens; `Authorization:
  Bearer` accepted wherever the cookie is; list/revoke in the account
  sheet; `python -m fullpod_server.client --token`. Same stdlib-only
  posture as the rest of auth.

## Deploy drift: what the green checkmark doesn't prove

The CD path works (`docs/deploy-fly.md` §7) but a few things can drift
without anything going red. Ranked by how much they'd hurt:

- **Nothing reports the deployed SHA.** `deploy.sh` prints it at deploy
  time and then it's gone: the app exposes no version, so "what is on
  fullpod-dev right now?" is unanswerable from outside. Bake it in —
  `--build-arg GIT_SHA` (plus a `-dirty` marker when the tree isn't
  clean) into an image env, surfaced in `/api/status`. This is also the
  only way to catch the next item.
- **A by-hand `deploy.sh dev` ships the working tree, not a commit.**
  The dirty-tree prompt is the only guard and `-y` skips it (CI passes
  `-y`, correctly — its checkout is clean). Now that promotion exists,
  by-hand deploys should be the exception; stamping the SHA makes an
  unreproducible box visible instead of silent.
- **Card data ages invisibly.** The Scryfall oracle bulk is its own
  cached image layer and is never re-fetched unless `ORACLE_REFRESH` is
  bumped (§5c), so a promotion can ship a months-old card index and new
  sets are just quietly missing. Either a monthly scheduled deploy with
  `--refresh-cards`, or surface `cards.meta.json`'s date in
  `/api/status` so staleness is at least legible (`derived-data.md`
  already treats provenance as a first-class thing).
- **No cold build ever happens.** Fly builds on a Depot builder whose
  layer cache is shared with by-hand deploys — the first promotion
  reused 31 layers and did ~4 s of real work. That's the upside; the
  downside is that nothing proves the image still builds from zero, so
  rot in the engine clone/patch stage would only surface when the cache
  is evicted, at the worst possible moment. A monthly cache-busting
  build (no deploy) would keep it honest.
- **`superfly/flyctl-actions/setup-flyctl@master` is unpinned** — the
  one moving dependency in the repo. CI already installed 0.4.104 while
  the dev box has 0.4.103. Pin it.
- **CI never touches the engine, so green means "unit tests pass".**
  Post-deploy `/healthz` only proves uvicorn is up, not that a game
  starts. `make smoke` already accepts `SMOKE_BASE=https://host`, so the
  deploy job could run it against the box it just deployed.

## Code health

Landed 2026-09-16 (so it isn't proposed again): CI deploys from a
`deploy/dev` branch (`docs/deploy-fly.md` §7). The `FLY_API_TOKEN` secret is
set and a promotion has run green end to end, so the path is complete.

Landed 2026-09-15 (so it isn't proposed again): ruff lint + formatter
config in `server/pyproject.toml`, CI on every push
(`.github/workflows/ci.yml` — server job on Python 3.12 like the image,
client job type-checks), and a hermetic suite (precons come from
`server/tests/data/mage-root`, so no engine checkout is needed). `make
check` runs exactly what CI runs. Everything below is unstarted.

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
  `_require_llm` at seat-add time, and the `cpu` coercion each caller of
  `_resolve_ai_deck` computes. Fold into one rule.
- Smaller: two identity idioms in `app.py` (`Depends(identity)` 25×,
  `_identity_from_cookies` 6× — standardise on the dependency);
  `web/src/api.ts` repeats method/headers/`JSON.stringify` across 35 fetch
  calls (one `post()` helper); no Scryfall attribution line in the lobby
  footer, which `docs/deploy-fly.md` §2 asks for.

## Derived data: what is still open

Landed 2026-09-15 (design record: `docs/derived-data.md`): one entry point
(`python -m fullpod_server.preprocess`, `make data`) builds the three seeded
artifacts; the image calls it instead of re-deriving the engine card list
with a shell grep, which had silently dropped six real cards (`Henzie
"Toolbox" Torre` among them) from every deployed box; `flavor-names.json`
is generated, not committed; each artifact writes a `.meta.json` with its
upstream, row count and build time; a seeded card index whose schema
predates the running code now logs an error naming the fix.

- **Nothing consumes the provenance.** The `.meta.json` files exist and no
  code reads them. Surface them on `/api/status` or the admin health panel
  (artifact, upstream, rows, age) so a stale seed is visible without
  shelling into the box, and consider a CI check that fails when the alias
  file is older than the newest set in the oracle bulk.
- **The lazy artifacts are still unmodelled**: printings (7-day TTL),
  gameplans (decklist hash), AI decks (kept forever), the engine H2 DB
  (image build). They don't belong in the build step, but they have no
  eviction, no size bound and no provenance either. Decide whether they
  want the same manifest treatment or an explicit "these are caches" rule.
- **Curated card-name tables still live in source**: `brackets.py`
  (mass land denial, extra turns), `deck_gen.py` (`FAST_MANA`),
  `precons.py` (`KNOWN_COMMANDERS`). Same class of checked-in card data as
  the alias file was, much smaller, and each is a judgement call rather
  than a pure derivation — so they may be *correct* as source. Worth a
  decision either way rather than drift.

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
- Take generated decks off the user path entirely (see "Authoring
  pipeline" under Golden opponents) — this replaces the old "make
  generation a job with progress" item, which engineered around the
  timeout instead of removing the request.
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

**Headless client** (`docs/api.md`)
- `make smoke` isn't in CI (needs a built engine); run it by hand on every
  engine pin bump until there is a runner with the engine image.
- Golden-deck validation in bulk = `client.play()` per deck with
  `PLAY_LANDS` plus a "cast the commander when offered" policy.

**App health** (`docs/app-health.md`)
- A real pager (webhook / Sentry alert rule) once someone other than the
  owner depends on the box; today: the lobby banner and the daily digest.
- Engine-side pilot decision latency (requested → answered) — the pilot
  log only gives the LLM round trip.
- Reports could carry a client-side screenshot / console tail; today the
  server attaches the events and the pending decision.

**Game runtime** (`docs/game-runtime.md`)
- `WarmPool(size=2)` once two people start games within ~15 s of each
  other regularly (tables).
- Engine boot on Fly is ~4× slower than the dev box (≈60 s to ready after
  a cold wake); profile the JVM start / card DB load in the container.
- Spectator link for tables (read-only stream).
- Plan tiers with their own budget caps; self-serve upgrade / payment —
  not before launch.

**Client** (`docs/board-ui.md`)
- **Bug (2026-09-16, reported by a friend): a card with two mana abilities
  loses one of them.** Crystal Vein (`{T}: Add {C}` / `{T}, Sacrifice: Add
  {C}{C}`) + Forest, casting Fellwar Stone (`{2}`): the player wants to sac
  the Vein alone and keep the Forest up, and the app won't let them. Cause,
  client: `refMap` (`GameView.tsx`) is keyed by card id, so two options
  with the same `ref.card` collapse to the last one, and the loser is also
  dropped from `looseOptions` (its card *is* in the map) — one ability is
  unreachable, which breaks the "no legal choice is ever unreachable" rule
  in `docs/board-ui.md`. Fix: when a card carries more than one option, a
  tap opens a picker (the "ability picker as a tap-menu" follow-up below is
  this, made a bug), or at minimum the extra options stay buttons. Same
  shape affects any permanent with several activated abilities.
  Second half, engine-side: letting the auto-tapper pay taps the Forest
  first, *then* asks "1 from the Vein or sac for 2"; choosing sac after
  the Forest is already tapped overpays — Forest tapped, Vein in the
  graveyard, `{C}` wasted — and the player then couldn't cast their
  commander (the cast prompt turned into a Twilight Mire colour choice —
  reproduce, the report trails off there). Check whether the fork's
  `ManaColorChooser` / XMage's payment order can offer the multi-ability
  source before tapping the plain lands, and whether ↶ Undo was offered at
  that point (it should be the escape hatch for exactly this). This is the
  first report the feedback queue above would have carried with its
  replay-at-step.
- **Keyboard shortcuts** (2026-09-16): desktop play is all mouse. Space =
  the pass/primary answer (pass priority, "no" to a yes/no, declare the
  chosen attackers/blockers), Esc = cancel a target/mana choice, `1`–`9` =
  the Nth option in a button panel, `L` = toggle log, `U` = undo, `?` =
  a cheat sheet. Only while a decision is pending and no text field or
  sheet has focus (the card sheet already takes Esc — `Board.tsx`).
  Space must never answer a decision that arrived in the last ~300 ms (a
  held key or a double tap on the previous prompt would pass the new one).
  Replay: Space play/pause, ←/→ step.
- **Bug (2026-09-16, reported by a friend):** Tireless Provisioner's
  landfall ("create a Food token or a Treasure token") is offered as
  **Yes / No**, where Yes = Food and No = Treasure. Not card-specific: XMage
  asks this through `chooseUse(…, trueText="Food", falseText="Treasure")`,
  `HumanPlayer.chooseUse` ships the labels as `UI.left.btn.text` /
  `UI.right.btn.text` on the ASK message, the bridge's `buildAskChoices`
  (`BridgePublishedQueryBuilder.java`) drops them, and `options_for`
  (`bridge_protocol.py`) hardcodes `Yes`/`No` for every `boolean` result.
  Fix: fork commit — boolean results carry `yes_text` / `no_text` when the
  engine set them; server — `options_for` uses them as the labels (ids stay
  `yes`/`no`, so pilots, replays and the golden fixtures are untouched);
  client — the on-board pass button (`passOption.label`) must not show
  "Treasure" as the pass. Same seam fixes every other two-way `chooseUse`
  (modes, "which player", cost alternatives). Pilot prompt gets the labels
  too — Haiku deciding "Yes" for Food is a guess today.
- Continuous boards are stored whole in `events.jsonl` (every distinct
  board, ~2 KB lean at turn 3, more late); measure a full Haiku game and
  move to a delta encoding if replay downloads get heavy.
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
- Game-scoped RNG — phase 7 of "Pause and resume a game" above.

**Launch** (`docs/roadmap.md`, `docs/soft-launch-auth.md`) — parked until
the testing days are done: prod deploy + secrets, machine size, domain,
invite list. (Resend sender is live on dev since 2026-09-15 via grimoire's key.)
