# Full Pod — TODO

Open work only. What is built and why lives in `docs/` (index:
`docs/README.md`); this file never restates it.

## Decisions in force

- **No prod deploy yet** (user decision, 2026-09-15): many days of testing
  on `fullpod-dev` first. B1–B6 in `docs/roadmap.md` stay parked; nothing
  here should assume a public host.
- Haiku pilots only; Opus drafts decks, Sonnet writes gameplans
  (`CLAUDE.md`).

## Board legibility: "why can't I target that?"

Reported 2026-09-15 as a bug ("Cut Down only lets me pick my own
creature"). The log (dev game `adadc699bd0b`) showed the engine was right:
the opponent had stolen the player's Moon-Circuit Hacker (seq 142), then
equipped Swiftfoot Boots on it (seq 179), so it had hexproof when Cut Down
was cast. Nothing on screen said so — the opponent's compact row shows a
thumbnail with no attachment or granted-keyword marks, and the prompt was a
bare "Select a creature with total power and toughness 5 or less".

- **Attachments on the card**: equipment/auras attached to a permanent
  render as a badge or a tucked mini card behind it (the board snapshot
  already appends granted abilities to `rules`; the bridge knows the
  attachment — expose `attached_to` / `attachments` ids).
- **Granted keywords**: hexproof / shroud / protection / indestructible
  / flying etc. as small icons on the mini card, from `rules` deltas
  against the printed card (the `modified` flag exists already).
- **Control change**: a stolen permanent shows its owner ("yours,
  controlled by Oloro") and the "gains control" event gets a toast /
  log highlight, not just a line in the engine log.
- **Prompt explains exclusions**: when a decision has fewer targets than
  creatures on the board, say why for the obvious ones ("Moon-Circuit
  Hacker: hexproof") — the engine's `possibleTargets` doesn't give
  reasons, so derive from the same keyword set client-side.
- Long-press on an opponent's mini card should open `CardSheet` with the
  *current* rules (granted abilities included), not the printed text.

## Log lines link to cards

The game log is plain text (`GameView.tsx` `logLine` → `ManaText`), so
"Oloro casts Swiftfoot Boots [58c] from hand" can't be tapped to see what
Swiftfoot Boots does — the player has to know the card or find it on the
board. Goal: every card name in the log is a tap target that opens the
existing `CardSheet` (image + rules, text-only fallback).

- **Recognise names**: the engine's messages carry the card name followed
  by its observer short id (`Name [58c]`); parse `Name [id]` spans into
  links rather than fuzzy-matching names. Strip the `[58c]` from the
  visible text (keep it as `data-ref`).
- **Resolve the card**: by name via the card-data lookup the sheet
  already uses (`cards.get(name)`); when the id is a permanent that is
  still on the board, prefer the board card so the sheet shows current
  state (granted abilities, counters — see "Board legibility"). Fall back
  to name-only for cards in hand/library/graveyard.
- **Highlight on the board**: hovering/holding a log link glows the
  matching permanent(s) if present; tapping a board card could scroll the
  log to its last mention (later).
- Same treatment for `decision.taken` labels (the chosen card/target) and
  the stack line, so one component renders "card mention" everywhere.
- Also want: `engine.message` texts are already emitted server-side —
  consider having the server pre-split them into `{text, refs:[{name,
  id}]}` so replays/headless clients and the LLM prompt agree on what a
  mention is, instead of regexing in the client.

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

## Make the stack legible

Today a non-empty stack is one muted line of names in the action bar
(`GameView.tsx` `pending.stack`). When something is on the stack the player
has to hold a mental model of *what* it is, *who* cast it, *what it targets*
and *in what order it resolves* — exactly the moment a wrong answer costs
the game. Goal: the player can see and inspect the stack in the game area
without leaving the priority prompt.

- **Data**: the engine already emits per-item `name`, ability context,
  `rules`, `owner` (controller) and `targets` (`BridgeCardFormatter.
  buildStackItem`); `bridge_protocol.py` keeps only names. Pass the items
  through (`pending.stack: StackItem[]`, keep a `stack_names` for the LLM
  prompt) and record them on the `priority` event so replays/undo show
  the same thing.
- **Render** the stack in the game area (not the action bar): a small
  column/pile near the centre of the ring, top of stack visually on top,
  each item as a mini card (image via the existing `CardImage`, text-only
  fallback keeps working) with controller colour, an ability blurb for
  triggered/activated abilities, and target arrows or a "→ target" label.
  Empty stack = nothing rendered.
- **Inspect**: tapping a stack item opens the existing `CardSheet` with
  the item's rules/ability text and targets; long-press semantics same
  as board cards (`useLongPress`).
- **Prompt copy**: when the stack is non-empty, the priority bar says
  what's about to resolve ("Sheoldred's Edict (Opponent) will resolve —
  respond or pass") instead of the generic "Tap a glowing card".
- Later: highlight targeted permanents/players on the board while the
  item is on the stack; animate resolution off the event stream
  (`docs/board-ui.md` motion follow-up).

## Code health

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
invite list. (Resend sender is live on dev since 2026-09-15 via grimoire's key.)
