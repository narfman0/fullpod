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

## Card choices are a bare list of names

Reported 2026-09-16: being asked to pick a card gives a list of names and
nothing else — no way to see what any of them does before choosing. The log
got card links (`LogText`, 2026-09-15); the *decision* UI didn't, which is
the place it matters most, because here you are being asked to commit.

Where it happens (`GameView.tsx`): an option only becomes a tappable board
card when `o.ref.card` resolves to something currently visible (`refMap`
against `visible.ids`). Everything else falls through to a plain button
rendering `ManaText text={o.label}` — twice, in `looseOptions` (the on-board
action bar) and in `buttonPanel` (the off-board panel). So exactly the
prompts where you *can't* see the card are the ones that render as text:
search your library, choose from graveyard/exile, reveal-and-pick, modal
spells, and any hidden zone.

- **Make the option name a card link**, reusing the `CardSheet` opener and
  the mention plumbing `LogText` already has (`MentionContext`: `card` /
  `ensure` / `byUid` / `open` / `highlight`). Tap the name → sheet; tap the
  button body → still answers, so choosing never gets slower. Needs a
  deliberate hit-target split (a name link inside a button), or an "ⓘ" /
  long-press affordance — `useLongPress.ts` is already the idiom on the board.
- **Resolve by name from the server, not by parsing the label.** The log's
  trick (`Name [58c]` uid spans) doesn't apply — option labels are built as
  `name (action · cost)` by `_choice_label`, and `ref.card` is the bridge
  stable id, not the 3-char observer uid. The card name is right there in
  `choice["name"]` server-side, so add it to `OptionRef` (`name?: string`)
  in `_choice_ref` and have the client look up that, exactly-named. Cheaper
  and more reliable than re-splitting the label client-side.
- **Prefer live state when there is any**: if `ref.card` matches a board
  permanent, open the board card (granted abilities, counters) like the log
  links do; otherwise the printed card by name.
- Same treatment for the `pending.message` body — prompts embed
  "Your hand: A, B, C" and "Incoming attackers: …" (`_choice_label`'s
  siblings in the message builder), which are card names rendered as text
  today.
- Once options carry a name, the `notTargetable` hint ("Not targetable — X:
  hexproof") can link its names too.
- Check the replay/spectator paths get it as well, as the log links did.

## Lay the battlefield out in rows by type

Requested 2026-09-16: creatures on top, artifacts and enchantments in the
middle, lands at the bottom — how a real board is arranged — instead of one
undifferentiated block.

Today every battlefield is a single flat `CardRow` (`Board.tsx`), and the
bridge hands it over **sorted alphabetically by name**
(`BridgeGameStateBuilder`), so a 20-permanent board is a wall of cards in an
order that means nothing to a player.

**The blocker is that the client doesn't know what anything is.**
`BoardCard` has no type field and `permInfo` never sends one — even though
the bridge already calls `perm.isCreature()` and `perm.isPlaneswalker()`
internally (to decide whether to send power/toughness and loyalty) and
already sends `is_land` for cards in *hand* via `buildCardInfoMap`. So the
fix is a small fork change: send the card types on battlefield permanents
too, and close that asymmetry.

- **Don't group from the card cache instead.** `cards.get(name)?.type_line`
  is the *printed* type, is lazily fetched (so rows would reshuffle as
  requests land), and is wrong exactly when it matters — an animated land,
  Opalescence, Lignify. The engine's view is authoritative, the same
  posture as "current rules beat printed text" in the card sheet.
- **Row order and what goes where**: creatures (top), then
  artifacts/enchantments, then lands (bottom). Planeswalkers need a
  decision — own row or with creatures. Empty rows collapse rather than
  leaving a gap. A permanent with several types (an artifact creature) goes
  in the first matching row, not both.
- **Which end is "bottom" for an opponent?** Your board sits at the bottom
  of the screen, so lands-at-the-bottom puts them nearest you, which is
  right. Ring seats are at the top, where the same rule puts their lands
  furthest from them and adjacent to the middle of the table. Decide
  whether opponent tiles mirror the order; paper boards do, because each
  player's lands sit closest to that player.
- **Tuck attachments with their host** rather than leaving equipment and
  auras loose in the artifact/enchantment row — `attached_to` /
  `attachments` already carry the relationship, and "attachments are a
  badge, not a tucked mini card behind the host" is already a known gap in
  `docs/board-ui.md`. The two want doing together; grouping by type without
  this actively separates an Aura from the creature it is on.
- **Ring tiles may not want rows.** They cap at 12 thumbs with "+N" and are
  ~52 px tall; three rows there could be worse than one. Decide whether
  mini tiles group, stay flat, or just sort by the same key without
  breaking rows.
- **Keep the order stable.** These cards are tap targets during decisions;
  if a permanent moves between rows or shuffles within one on every board
  update, people mis-tap. Sort within a row by a stable key (the bridge's
  name sort is at least stable) and never reorder on tap/untap.

## Animations: optional, fast, Arena-like — and switchable off

Requested 2026-09-16: motion that makes the board feel alive the way Arena
does — cards moving to the stack, attacks going somewhere, damage landing —
kept *fast*, and disableable from a settings menu.

**The blocker is data rate, not CSS.** Board updates only arrive on the
human's priority windows (`docs/board-ui.md` known gaps), so between stops
the client jumps from one board to another with everything already moved.
You cannot animate what you never saw happen. Continuous board updates are
already a carried-over follow-up; this task depends on it, and doing the
motion first would just add easing to a teleport.

- **Drive motion from the event stream, never from board diffs.** The
  non-negotiable rule (`CLAUDE.md`) is that user-visible features hang off
  the append-only stream; the log, undo and replay already do. An animation
  is a rendering of an event (`engine.message`, stack push/pop, zone
  change), which is also the only way replay gets the same motion for free.
  Diffing two board snapshots would be a second, mutable source of truth.
- **Events probably need to say more than they do.** Today a card arriving
  in the graveyard is inferred from a new board; a "moved X from Y to Z"
  event is what an animation actually needs. Check what the bridge already
  emits before inventing anything — this is likely a small fork change and
  should be one, so replays and the headless client see it too.
- **The motions worth having** (ranked): card → stack on cast; stack →
  resolution; attackers stepping toward the seat they're attacking (the
  ring already knows where each seat is); damage / life-total ticks; cards
  moving to graveyard/exile (lands where the new zone piles are, so the
  piles are the animation's destination); untap/tap.
- **Fast means fast**: ~120–200 ms per motion, never blocking input, and
  never queueing — if events arrive faster than the animation, skip to the
  final state rather than falling behind. A player holding priority must
  never wait on motion.
- **Settings menu — the app has none yet.** Toggles today are scattered and
  ad-hoc (`fullpod.cardScale` slider in the game header, smart stops /
  full control, show/hide log, `fullpod.deckView`, all direct
  `localStorage` reads). This task should create the one place they live —
  an account/settings sheet — and move the existing ones into it rather
  than adding a fourth pattern.
- **Three states, not a checkbox**: System / On / Off, defaulting to
  System. `prefers-reduced-motion` is already respected ad-hoc in three CSS
  rules (spinner, actionable glow); consolidate on a single
  `data-motion` attribute on `.game` (or `:root`) so one rule governs
  everything and the existing per-rule media queries collapse into it.
  Reduced-motion must remain a real "off", not a slower version.
- Replay should honour the same setting — it is the same `Table`.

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
- Continuous board updates (today only on the human's priority windows) —
  now also the blocker for animations, see that section.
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
