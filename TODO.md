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
capture with the step and provenance, a three-state status dropdown (no
status · in progress · closed — closed leaves every list), a "what was
done" notes log, the queue API, the reporter's Account sheet, email on
close, the optional webhook. Decision in force (user,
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
duplicate) · proposed fix · how to test · tier — as a note, leaving the status at
no status. When the owner sets it in progress (or says so), it branches,
fixes, tests (a replay-based regression test from the seed + recorded
decisions is the ideal), opens a PR (`external_ref`), adds "what was
done", and never promotes to dev on its own (user rule 2026-09-16); the
owner closes it. Engine-tier
fixes stop at fork commit + pin until CI has an engine runner. Its
guardrails (budget per report/day, one run per transition, report text
and events are untrusted input, never touch `main`) are its own.

Order: run it by hand first against the backlog to calibrate the TL;DR
shape (the `/api/reports` queue and a token are all it needs), then
automate.

## End-to-end multiplayer pods: what is left (2026-09-16)

Investigated and mostly landed the same day (`docs/multiplayer-pods.md`
"Towards end-to-end pods"): tables close when their game ends and idle
ones are swept; `client.py pod` runs a 2–4 account pod (local: 2, 2+CPU,
4 humans; **dev: 2 humans through Fly's proxy, the first multi-human
game on the box**); the deploy job runs the two-human pod after the solo
smoke; a warm bridge per seat as a table forms with "Seating Bob…"
progress; idle-player nudge, "taking a while" and a host Skip;
spectators by code; invite by email landing on the table; phone layout
at four seats checked (no overflow). Still open:

- **A real phone.** The headless pod proves the server and the sockets,
  not a phone's browser through the QR — one game on dev with a friend's
  phone is the remaining gate, and the first thing to do with the next
  visitor.
- **Four humans on Fly, measured.** Locally a 4-human start is 13 s to
  turn 3 with three cold bridge JVMs; on the shared-CPU box it will be
  slower and heavier (server 1 GB + observer 1.5 GB + 4 × 512 MB). Run
  `client.py pod` with three guest tokens against dev once and read the
  numbers before deciding whether the box grows; the reserve-per-seat
  only helps when joins are spread out.
- **Compact ring tiles on phones.** At 390 px with three opponents the
  tiles take half the height because commander names wrap; one-line
  names with an ellipsis and stats on one row would give the board the
  space back.
- **Skip is unverified in a browser** (the server path is tested, the
  60 s idle marker and the button were type-checked only); watch it once
  in a real pod.
- Known and acceptable: two tables at once run but neither is resumable
  (one RNG per JVM); LLM seats at a pod cost 3× per decision (CPU is the
  default fill); no table chat.

## Card detail on hover / long-press, not a link inside the button

Asked 2026-09-17 (user): at a card selection (a decision shown as
buttons — cast/play/target options with a card behind them), the option is
a big button with a small hyperlink inside it that opens the card detail
(`CardSheet`). Two controls in one button is easy to mis-tap. Change it:

- Desktop: hovering the option (or the card) shows the card detail; the
  click is only ever the action. No inner link.
- Mobile: a short press actions the button; a long press (~400 ms, no
  movement) opens the card detail instead, and releasing it does not fire
  the action. Same rule for cards on the board and in hand where a tap is
  already an action (tap-to-cast, tap-to-target, tap-to-attack).
- Keep the keyboard path: the numbered shortcuts still action the button;
  `?`/help unchanged. Sheets must not open on hover while a sheet is
  already open.

Where: `GameView.tsx` option panel + `Board.tsx` card marks (`onClick` →
`CardSheet`), `app.css` for the hover affordance; `docs/board-ui.md`
"Decisions" gets the rule. Check with the Playwright recipe (hover on
desktop viewport; touch long-press via `page.touchscreen`/pointer events).

## Docs: describe the system as it is; retire the rearch narrative and mage-bench

Asked 2026-09-17 (user). The docs grew by accretion through the
re-architecture: `rearch.md` is a 13-section investigation-plus-diary
(options A/B/C, a spike, a module, a flip), and nine other docs still
describe the previous engine (observer, bridges, warm pool, MCP, Xvfb)
with a "since 2026-09-16" note pinned on top. A reader today should find
one description of the engine that exists, with the history in one place.

- **`docs/engine.md`** (new): the engine as built — one JVM, `SeatHost`
  over a loopback socket, `SeatPlayer`/`DecisionRenderer`/`GameHost`, the
  decision JSON, the record (`server_game_events.jsonl`), resume via the
  feeder, undo, the pilot, the CI harness, the numbers (5 s boot, 0.9 GB,
  0.1–0.4 s to first decision; Fly 20 s cold wake). Sections of
  `rearch.md` §9–12 and `engine-fork.md` fold into it.
- **`docs/rearch.md`** becomes the *decision record*: why (§1–2, the
  measurements of the five-JVM stack), the options (§3–5), what was chosen
  and what it bought (one table) — history, not a description of the
  present. Drop the step-by-step diary and the interim "done" sections.
- **Legacy references**: `game-runtime.md`, `save-resume.md`,
  `multiplayer-pods.md`, `app-health.md`, `deploy-fly.md`, `board-ui.md`,
  `server-layout.md`, `ai-opponents.md`, `phase0-metrics.md`,
  `cost-and-usage.md`, `decks.md` — rewrite the parts that say bridge /
  observer / warm pool / MCP / Xvfb / `xmage_launch` / mage-bench to say
  what happens now, instead of the pinned notes; keep a one-line "before
  2026-09-16 this was …" only where the history explains a design
  decision. `bridge_protocol.py`'s docstring and `decision JSON … the
  bridge published` phrasings in code comments: the JSON is ours now.
- **mage-bench**: `engine/mage-bench/` stays gitignored and unread; the
  `engine/configs/` server config it needed goes; the golden fixtures the
  server tests replay (`tests/fixtures/*.jsonl`) keep working and get a
  note on where they came from; `CLAUDE.md` drops the mage-bench bullet
  once nothing cites it.
- **`docs/README.md`** index and `README.md` architecture paragraph
  re-read end to end for the current shape.

Done when `grep -ri "mage-bench\|observer\|warm pool\|MCP" docs README.md CLAUDE.md`
returns only history in `rearch.md` and `engine-fork.md`.

## Upstream: which of our engine changes could be PRs to magefree/mage

Asked 2026-09-17 (user). The fork carries five engine commits plus
`Mage.Player.Seat` (`docs/engine-fork.md`); every one we can upstream is
one fewer to rebase. Deliverable: a list in `docs/engine-fork.md` with,
per change, upstreamable / fork-only / needs reshaping, and the first PR
opened. First read, to be verified against upstream `master`:

- **Likely upstreamable as is**: `BLOCKABLE_ATTACKERS` on the declare-
  blockers select (which attackers each blocker may legally block — a
  client wants it as much as we do); H2 open-with-retry and no lazy card
  loads during the scan (robustness); `LinkedHashMap` where iteration
  order leaked into shuffles (determinism — upstream has had seed bugs);
  the DFC face keyed beside its main card in `getPlayableObjects`
  (upstream's own GUI works around it; a fix at the source may be
  welcome or may break their marking — ask first).
- **Upstreamable with reshaping**: `GameOptions.gameSeed` (upstream has a
  fixed `-Dxmage.game.seed`; a per-game seed is a small, arguable
  improvement); `HumanPlayer` response window; `controllerId`/`shortId`
  on `CardView` (short ids are our naming; `controllerId` alone is
  generic).
- **Fork-only**: `ShortIdRegistry`, the event-log and replay-feeder
  collectors, `Mage.Player.Seat` (an embedding API upstream has no use
  for — though a "headless game host" module might interest them; ask on
  their Discord before writing a PR), the Java 21 / H2 2.4 build changes
  (upstream targets Java 8 for the client).

## Command zone on the board — done 2026-09-17

Shipped (`docs/board-ui.md` "The command zone", engine `pin/2026-09-17b`):
the commander as a card in every seat's zone strip with zone, tax and
commander damage; casts offered from the zone; harness proves the cast.
Left open: commander damage *taken* per source on the seat header
(the engine sends damage dealt per commander; the client can invert it
when there is a design for where it goes).

## Bug fixed 2026-09-17: "Unknown (3cc3a2fd) (activate)" at priority

Reported by the user while testing Meren (game `b1f8cf612e6c`, T7). Cause:
the engine keys a transforming double-faced card's front-face half
(`TransformingDoubleFacedCardHalf`, in hand — Growing Rites of Itlimoc)
as a playable object beside the main card; the views know only the main
card, so the seat got an unnamed "activate" next to the real cast. Fixed
in the engine (`pin/2026-09-17c`): faces are skipped, and any object the
views can't place is named from the game with its zone and logged at
WARN so the next gap shows itself. Harness: a Growing Rites deck lists
each copy in hand once. Still to close: a decision open when a game ends
is never written to the record (the collector buffers until the answer),
so the report's engine record had no trace of the choice — write pending
queries on `game_end`.

## Fork CI flake: a 60 s stall after "Select a starting player" (2026-09-17)

One run at `pin/2026-09-17b` failed: the bears harness answered the
starting-player question and then got no decision for 60 s (the game
takes 0.7 s here); the next two runs of the same code passed. Not
reproduced locally. The host now reports the game thread's state and top
frames on a timeout (`engine_stack`, `GameHost.awaitDecision`) and the
harness waits 120 s, so the next occurrence says whether the engine was
slow (a CPU seat thinking on a 2-vCPU runner) or stuck (a lost wake-up in
the HumanPlayer response window). If it is the latter, the fix is in
`waitForResponse`/`setResponse*` (the fork's response-window commit) and
belongs upstream too.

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

## Re-architect: XMage in-process as our own `Player` (docs/rearch.md)

Investigated 2026-09-16; the record with measurements is `docs/rearch.md`.
Today one game is five JVMs (+1.05 GB per game, ~105 MB of it the engine)
because XMage's only human `Player` is a network client, so mage-bench has
to be an observer + a bridge per seat. The engine's real API is 18 blocking
methods on `Player`; `Mage.Tests` already runs whole games in one JVM
through a scripted one. Rust and a port are recorded there as not-now /
not-on-current-evidence.

- [x] **Spike** (2026-09-16, `spike/seat` on the mage-bench fork,
      `docs/rearch.md` §8): a game in one JVM, `HumanPlayer` answered by an
      in-process listener vs `ComputerPlayer7`, to turn 3 — 8 ms to the
      first decision, 286 ms for three turns, 855 MB RSS for the JVM.
- [x] `narfman0/mage` (2026-09-16): fork of `magefree/mage`, branch
      `fullpod` = `xmage_1.4.61V1` + 5 engine commits carried from
      mage-bench (+3.3 k lines; server/remoting parts dropped) + the spike
      module; tag `pin/2026-09-16`; checkout `engine/mage`; builds in 34 s
      into `~/.m2-fullpod-engine` and the spike passes (`docs/rearch.md` §7).
- [x] `Mage.Player.Seat` (2026-09-16, `pin/2026-09-16b`, `docs/rearch.md`
      §9): renderer for all 15 query kinds into today's decision JSON,
      `SeatPlayer` with engine-side auto-pay, batch combat, `SeatHost`
      newline-JSON loopback service, harness (scripted seat vs CPU: lands,
      a cast with no mana prompt, an attack; socket round trip), CI on push.
- [ ] Harness coverage for what the bears can't reach: piles, amounts,
      modes, X, blocks against a CPU attack, a commander game; then the
      goldens (decision-stream diffs against the bridge path).
- [ ] Move the pilot loop (`magebench.pilot`) into `fullpod_server`; drop
      the second venv.
- [x] `FULLPOD_ENGINE=seat` (2026-09-16, `docs/rearch.md` §10):
      `seat_engine.py` + `seat_game.py`; smoke passes — engine ready in 5 s,
      first decision 0.1–0.4 s, 0.9 GB idle, one JVM.
- [x] Proven on the seat engine (2026-09-16): two-human pod, undo (harness),
      LLM seats (`pilot.py`, in-house), resume (feeder in the engine).
- [x] Flipped (2026-09-16, `docs/rearch.md` §11): the seat engine is the
      engine; `xmage_launch.py`, the pool, observer, bridges and Xvfb are
      gone; image and CI build the fork at `engine/mage.pin`.
- [x] Deployed to dev on the new engine (2026-09-17, with permission):
      cold wake → engine ready in 20 s (target ≤ 30 s; was ~60 s), smoke
      and pod green on the box; `FULLPOD_JVM_HEAP_SEAT=3072m` on the 8 GB
      machine. The image build forks javac (the remote builder OOM'd).
- [ ] Playwright checks in CI on the new engine (the local recipe works).
- [ ] Then: AppCDS/CRaC for the 5 s engine boot; revisit a Rust host only
      once the seam is a socket protocol.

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
- ~~Audit decision kinds~~ — done 2026-09-16 (`docs/board-ui.md` "The
  audit"): three more traps found and fixed beyond the day's reports
  (pile choices were unanswerable; every `GAME_CHOOSE_CHOICE` carried a
  rejected Pass; the empty window's and mana prompt's "Yes" were
  invalid), and amounts got a number input.
- Bridge session not restored after a ping timeout (report
  `f4c67e2c56`): when the engine stalled, the human bridge logged "Ping
  failed" and its seat never reconnected to the match; the spectator
  session did. Engine-tier; look at `SessionImpl` reconnect for a bridge
  in a game.
- Health: count games alive on the engine vs games the app knows, alert
  on orphans (cold-path games still leak on abandon).
- Keyboard follow-ups (`docs/board-ui.md` "Keyboard"): Arena's Enter /
  Shift+Enter (pass until the opponent acts / pass the turn) need a
  server-side "until end of turn" stop rule; a held-Ctrl temporary full
  control would need stops sent on keydown/keyup.
- Replays and a game notation — investigated 2026-09-16
  (`docs/replay-notation.md`). Correction: the 21 MB game was a headless
  client stuck in a loop, not a played game; real games are 0.4–5 MB,
  85–97 % boards at 5–10 KB per decision stop. The record is already the
  seed + ~100 KB of decisions (the resume feeder replays it); boards are
  keyframes and are not derivable client-side (the engine is the
  reducer). Order: (1) ~~split the replay stream~~ — landed 2026-09-16
  (1.07 MB → 182 KB first paint, keyframes as you scrub); (2) fork: the engine record
  keeps a `state_hash` instead of a full state per decision (1.7 MB →
  ~100 KB); (3) render FPN, the notation in the note, from the record —
  "Copy game" on History and at the top of a report; (4) later, import
  FPN → decisions → the feeder from the seed ("paste a game and watch
  it"), which only needs (3) to stay 1:1 with the record's response
  fields.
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
