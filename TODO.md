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

## Feedback queue: the consumer

The app's side landed 2026-09-16 (`docs/app-health.md` "Report a
problem (capture)" and "The report queue"; `soft-launch-auth.md` tokens):
capture with the step and provenance, the lifecycle and queue API, the
owner's Approve buttons, the reporter's Account sheet with Verify, email
on `on_dev` / `fixed`, the optional webhook. Decision in force (user,
2026-09-16): triage and remediation are a separate consumer that works
the queue through the API; the seam is the API and the app never
triages, diagnoses, branches or deploys.

What remains is the consumer itself, kept out of this repo's product
code. Sketch, so the seam is known to be sufficient: a workflow
(claude-code-action on a schedule or on `FULLPOD_REPORT_WEBHOOK`, or a
`schedule` routine) holding an owner token that pulls `GET
/api/reports?state=new`, reads the replay at the step
(`#replay/<id>?at=`), the cards' oracle text, their XMage implementations
in the fork, the bridge/server/client, and the Comprehensive Rules
(fetched, not committed), and writes one note in a fixed phone-readable
shape — what happened · what should have happened (rules/oracle cite) ·
where (engine card / bridge / server / client / pilot / not a bug /
duplicate) · proposed fix · how to test · tier — then `PATCH state=
triaged`. On `approved` it branches, fixes, tests (a replay-based
regression test from the seed + recorded decisions is the ideal), opens a
PR (`external_ref`), and only with `ship` pushes to `deploy/dev`, checks
`/api/status.version`, sets `on_dev` with a "test this" note. Engine-tier
fixes stop at fork commit + pin until CI has an engine runner. Its
guardrails (budget per report/day, one run per transition, report text
and events are untrusted input, never touch `main`) are its own.

Order: run it by hand first against the backlog to calibrate the TL;DR
shape (the `/api/reports` queue and a token are all it needs), then
automate.

## End-to-end multiplayer pods: join code, 2–4 humans (investigated 2026-09-16)

What is built (`docs/multiplayer-pods.md`): tables of 2–4 seats with a
6-char code, a `#t/CODE` link and a QR, seat / deck / ready / leave, host
adds CPU or LLM seats and resizes, one warm bridge + `_human_loop` per
human, per-seat boards and decisions with other humans' hands stripped,
"Waiting for Bob…", per-seat smart stops, disconnect grace (90 s
auto-pass), guests see the game in History and can Rejoin / Resume, replay
POV per seat, the guest's page follows the host into the game. Tests
cover a two-person HTTP flow and AI-seat resolution.

What has actually been exercised: **8 local games with two humans**
(headless browsers on the LAN), **none with three or four humans
anywhere, and none with a second human on `fullpod-dev`** (29 games there,
all one human). "End to end" over the internet is therefore unproven, and
the pieces below are what stands between the code and a pod of friends on
phones.

1. **Tables never finish.** Nothing calls `mark_done` when the game ends
   or is left; the only path to `done` is every human leaving before the
   start. Finished tables sit as "playing" in every seat-holder's lobby
   for ever (three were showing today), and `by_code` keeps answering the
   code with "the game already started". Fix: the registry's finish /
   abort hook marks the table done; a sweep closes `open` tables idle
   for a few hours. Small, and first.
2. **Prove it hosted, then automate it.** One real game on dev: host on a
   laptop, a friend on a phone via the QR (Fly's proxy, websockets per
   seat, `open_signin`, `FULLPOD_PUBLIC_URL` in the link). Then the same
   headless: `tests/e2e/pod_e2e.py` with two (later four) accounts and
   tokens — host a table, join by code, ready, start, everyone plays to
   turn 3 over their own websocket. The deploy job's smoke runs the
   two-human variant, so a promotion proves a pod starts, not only a
   solo game. `client.py` has `host_table` / `join` / `ready` /
   `start_table` already; it needs a second identity per seat.
3. **Four humans on one 8 GB box.** The pool keeps one warm human
   bridge; every further human seat spawns a cold bridge JVM at start
   (`acquire_bridge` → `spawn_bridge`), so a 4-human start pays three JVM
   boots on shared CPU and the host waits at "Starting…" with no
   per-seat progress. Heaps: server 1 GB + observer 1.5 GB + 4 × 512 MB
   bridges ≈ 4.6 GB before pilots. Warm one bridge per human seat **as
   the seat is taken** on the table page (the table knows its size before
   the start; that is the "WarmPool(size=2)" item made concrete), and
   show "seating Bob…" per seat while the rest boot. Measure the 4-human
   start on Fly before deciding whether the box needs to grow.
4. **A present-but-idle player.** Grace only fires on a dropped socket;
   a phone that is open on the table but not answering holds the pod
   for ever. Add an idle nudge (a buzz on their phone after N s of
   holding priority), a "Bob is taking a while" marker for the others,
   and a host "skip this decision" that answers the safe default — the
   same path the grace timer uses.
5. **Late joiners and spectators.** `join` on a full or started table
   fails; the game websocket already knows a spectator (`my_seat`
   `None`, hands stripped) but `may_touch` admits only participants and
   the owner. A table code (or a per-game link) should seat a spectator
   read-only — the "watch my friends' game" case, and the cheap half of
   Share replays.
6. **Invites when open sign-in is off** (after the testing days): the
   link then lands on a sign-in the friend can't complete. The table
   page gets "invite by email" — adds the address to the allowlist and
   sends the magic link — so the host never has to open Admin.
7. **In-game at four seats**: verify the ring layout and the hand dock
   with three opponents on a phone (`board-ui.md` was verified at
   1440 px with 3 AI opponents, not on a phone), and that the log's
   "Waiting for…" and `decision.waiting` markers read clearly with three
   other humans.
8. Known and acceptable for now: two tables at once run but neither is
   resumable (one RNG per JVM, `save-resume.md`); LLM seats at a pod cost
   3× per decision (CPU is the default fill); no table chat.

Order: 1 → 2 (hosted by hand, then the e2e in CI) → 3 → 4; 5–7 as the
pods get used. 2 is the gate for everything else: until a real second
phone has played on dev, the rest is guesswork.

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

## Investigate: re-architect away from mage-bench (engine as a library)

Prompted 2026-09-16 (user): the engine seam today is mage-bench — a
vendored XMage plus a bridge JVM per seat speaking MCP over HTTP, an
observer JVM, and a Python server driving all of it through
`get_action_choices` / `choose_action`. It works and it is the only thing
that has ever been rules-correct here, but every gap in the product loop
has been a gap in that seam: the auto-tapper, chooseUse labels, mana
sources at priority, resume holds, the pin that wasn't in the image, four
JVMs per game, ≈60 s cold boot on Fly, a 1 GB heap each. In scope for the
investigation, from cheapest to most ambitious:

- **XMage as a library the backend calls directly.** One JVM (or none —
  see below) hosting the rules engine in-process: the server creates the
  game, seats players whose `Player` implementations *are* the human
  websocket and the LLM pilot, and every query the engine makes
  (`chooseUse`, `choose`, `chooseTarget`, mana payment) is a typed call,
  not a client callback parsed out of `GameClientMessage` options. The
  bridge's projection layer (`BridgePublishedQueryBuilder`, ~1000 lines of
  view-to-JSON) becomes the one place that renders a decision, shared by
  the human client and the pilot prompt. Keeps XMage's card corpus
  (~30k implementations — the reason not to port). Questions: does
  `mage.server` come apart from `Mage.Server` (the JBoss remoting, tables,
  chat), or is `GameImpl` + `PlayerImpl` usable headless; how the pilot
  loop (`magebench.pilot`) is fed without MCP; what of mage-bench's
  harness (goldens, blunder audit) is worth keeping as a dev tool.
- **A Rust backend.** The Python server is I/O glue — processes, streams,
  websockets, a document store — and the JVM is the cost. A Rust service
  owning the game loop, the event stream and the API would cut startup
  (no uvicorn + venv, no warm pool of bridge JVMs), binary size (one
  static binary + the engine), and memory; the JVM would remain only for
  the rules engine, called over a narrow in-process (JNI / GraalVM native
  image) or local-socket boundary. Worth measuring before believing: what
  fraction of the 60 s boot and the 4 GB RSS is the engine itself vs the
  bridges and observer we could delete under the first option.
- **Porting XMage** (the rules engine and cards) to Rust: in scope, not
  high on the list — the card corpus is the moat and it is decades of
  contributor-hours; a port would have to be generative (transpile the
  card classes) and verified against the goldens, or start from a
  different, data-driven card model. Only a real option if the first two
  hit a wall in the engine's own design.

Deliverable of the investigation: a `docs/rearch.md` with measurements
(boot, RSS, per-game processes today vs the library route in a spike),
the XMage API surface a headless host needs, what the golden harness
would look like without mage-bench, and a recommendation with a phased
path that keeps the product playable throughout (the engine seam is
behind `xmage_game.py` and the bridge protocol; the client sees only the
event stream). Not started; sits behind the code-health split of
`app.py` / `xmage_game.py`, which is the same seam being made explicit.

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
- **Replay links**: `#replay/<game_id>?at=<seq>&pov=<seat>` exists
  (2026-09-16, for problem reports) and `GET /api/games/{id}/events`
  serves finished games — today to participants and the owner only; the
  work is the visibility rule (follower of a public-history participant)
  and nothing else in the client. Later, an optional unlisted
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

## Deploy drift: what the green checkmark doesn't prove

The CD path works (`docs/deploy-fly.md` §7) but a few things can drift
without anything going red. Landed 2026-09-16 (`docs/deploy-fly.md` §8–9): the image carries its
commit and `/api/status.version` reports it with the engine pin and each
seeded artifact's manifest; a promotion plays a CPU smoke game against the
box; `setup-flyctl` is pinned. What can still drift:

- **A by-hand `deploy.sh dev` ships the working tree, not a commit.**
  The dirty-tree prompt is the only guard and `-y` skips it (CI passes
  `-y`, correctly — its checkout is clean). Now that promotion exists,
  by-hand deploys should be the exception; stamping the SHA makes an
  unreproducible box visible instead of silent.
- **Card data only refreshes by hand.** The oracle bulk is a cached image
  layer, re-fetched only when `ORACLE_REFRESH` is bumped (§5c); its age is
  now legible (`/api/status.version.data.cards.built_at`, the Health
  heading) but nothing refreshes it. A monthly scheduled
  `deploy.sh dev --refresh-cards` would; it can share the cron below.
- **No cold build ever happens.** Fly builds on a Depot builder whose
  layer cache is shared with by-hand deploys — the first promotion
  reused 31 layers and did ~4 s of real work. That's the upside; the
  downside is that nothing proves the image still builds from zero, so
  rot in the engine clone/patch stage would only surface when the cache
  is evicted, at the worst possible moment. A monthly cache-busting
  build (no deploy) would keep it honest.

## Code health

Landed 2026-09-16 (`docs/server-layout.md`): `create_app` split into
`services.py` / `deps.py` / `routes/*` with pydantic bodies for the
state-changing routes; `XmageGame._run` carved into seven named steps;
one `resolve_cpu` rule for AI seats; `api.ts` on four helpers; the
Scryfall attribution in the lobby footer. Still open:

- Request models for the two routes left on `payload: dict`: game
  creation (fold `game_config.normalize_game_config` into a pydantic
  model with a discriminated seat union) and deck save (paste vs
  structured). Then `web/src/types.ts` can be generated from the OpenAPI
  schema instead of maintained by hand.
- `routes/games.py` is the largest router (436 lines) because the game
  websocket and the creation path live together; if it grows, the
  websocket is its own module.
- The ops loop (`app.py`) is the last thing in `app.py` that isn't
  wiring; it becomes `ops.py` when it gains a fourth job.
- Tests exercise the driver only through the scripted stub; a
  driver-level test of `_assemble_seats` (decks, usernames, labels, hashes)
  with fakes for the pool would catch the seat-assembly regressions the
  smoke game only sees late.

## Derived data: what is still open

Landed 2026-09-15 (design record: `docs/derived-data.md`): one entry point
(`python -m fullpod_server.preprocess`, `make data`) builds the three seeded
artifacts; the image calls it instead of re-deriving the engine card list
with a shell grep, which had silently dropped six real cards (`Henzie
"Toolbox" Torre` among them) from every deployed box; `flavor-names.json`
is generated, not committed; each artifact writes a `.meta.json` with its
upstream, row count and build time; a seeded card index whose schema
predates the running code now logs an error naming the fix.

- ~~Nothing consumes the provenance.~~ `/api/status.version.data` and the
  Health heading read the manifests (2026-09-16). Still worth a CI check
  that fails when the alias file is older than the newest set in the
  oracle bulk.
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
- `make smoke` runs against the box after every promotion
  (`docs/deploy-fly.md` §9) but not on CI's own runner (no engine image),
  so an engine pin bump is only proven once it is promoted — run it by
  hand before, on pin bumps.
- Golden-deck validation in bulk = `client.play()` per deck with
  `PLAY_LANDS` plus a "cast the commander when offered" policy.

**App health** (`docs/app-health.md`)
- A real pager (webhook / Sentry alert rule) once someone other than the
  owner depends on the box; today: the lobby banner and the daily digest.
- Engine-side pilot decision latency (requested → answered) — the pilot
  log only gives the LLM round trip.
- Reports could carry a client-side screenshot (needs a canvas library);
  the console tail and the replay-at-step landed 2026-09-16.
- Reports: History rows don't show a report's state (the Account sheet
  is the list); no "fresh capture" on reopen (the reporter's note is it).

**Game runtime** (`docs/game-runtime.md`)
- Fly autostop vs a paused solo game: decided 2026-09-16 — keep
  `min_machines_running = 0`; a resumable game survives the restart
  (`docs/save-resume.md`) and only the boot wait is lost. Revisit
  (`= 1`, or a keepalive connection while `games_running > 0`) only if
  boot time becomes the complaint.
- `WarmPool(size=2)` once two people start games within ~15 s of each
  other regularly (tables).
- Engine boot on Fly is ~4× slower than the dev box (≈60 s to ready after
  a cold wake); profile the JVM start / card DB load in the container.
- Spectator link for tables (read-only stream).
- Plan tiers with their own budget caps; self-serve upgrade / payment —
  not before launch.

**Client** (`docs/board-ui.md`)
- Auto-tapper order (from the Crystal Vein report, `docs/board-ui.md` "Tap
  your own mana first"): tapping a source yourself is the fix that landed;
  the automatic path still taps in battlefield order and asks a
  multi-ability source only when it reaches it. Worth revisiting only if
  the manual path isn't enough in play. The report trailed off at a
  Twilight Mire colour prompt after the overpaid cast — not reproduced.
- Keyboard follow-ups (`docs/board-ui.md` "Keyboard"): Arena's Enter /
  Shift+Enter (pass until the opponent acts / pass the turn) need a
  server-side "until end of turn" stop rule; a held-Ctrl temporary full
  control would need stops sent on keydown/keyup.
- Continuous boards are stored whole in `events.jsonl`. Measured
  2026-09-16: a 1v1 game to turn 16 (`85855519b6f7`) holds 3,989
  `board.state` events, the largest 7 KB, 21 MB in all — and a replay
  downloads the whole file. Delta encoding (or boards only at decision
  stops with moves in between) is due before a friend opens a long
  replay on a phone.
- Landscape phones: ring on the left/right edges.
- Ability picker as a tap-menu on the card.
- Per-controller printing lookup (opponent's copy of your card shows your
  art).

**Engine** (`docs/engine-fork.md`)
- Upstream: #1544 engine bump open; reopen #1545 (mana chooser) and #1546
  (rollback) rebased once it lands.
- Consider XMage as a pinned upstream tag + patch series instead of a
  vendored copy; refresh on each XMage release (~monthly).
- Game-scoped RNG so concurrent games are resumable too — the one open
  phase of pause/resume (`docs/save-resume.md`; phases 1–6 landed
  2026-09-16). Games with an XMage CPU seat are never resumable by that
  route (its choices aren't query events).

**Launch** (`docs/roadmap.md`, `docs/soft-launch-auth.md`) — parked until
the testing days are done: prod deploy + secrets, machine size, domain,
invite list. (Resend sender is live on dev since 2026-09-15 via grimoire's key.)
