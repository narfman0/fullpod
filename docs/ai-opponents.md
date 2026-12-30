# AI opponents — design (as built, 2026-09-17)

How an AI seat gets a deck, a plan, a name and a brain. Server code:
`deck_gen.py`, `gameplan.py`, `precons.py`, `models.py` (the create body), the driver in
`xmage_game.py` (seats in `seats.py`); the pilot is `pilot.py`.

## Principles

- The engine enumerates legal options; the pilot only chooses among them.
  Invalid output → one reprompt with the legal list → safe default (pass /
  no blocks). Invalid-action rate is a tracked metric.
- Pilots are Haiku (`claude-haiku-4-5`). Play strength is not the current
  goal; the product loop is. Quality is spent where it is one-time and
  cached: decks are drafted by Opus (`FULLPOD_DRAFT_MODEL`), gameplans by
  Sonnet (`FULLPOD_GAMEPLAN_MODEL`). "Haiku shouldn't build decks."
- Everything expensive is cached by content hash and versioned so old
  artefacts regenerate lazily when the generator improves.

## Pilot types per seat

The New game wizard (and table host controls) pick a pilot per AI seat:

- **LLM** — `pilot.py` (the `pilot` tier: Haiku; `llm-providers.md`)
  with the deck's gameplan in its cached system prompt: the seat is a `SeatPlayer` in the engine and the model
  picks among `options_for(result)` — the same list a person is shown —
  with routine windows passed without a call (empty windows, Arena-style
  stops, mulligans by land count, the starting player, trigger order, and
  any yes/no the model has already said to answer "always" — its own map,
  keyed as the engine keys one, `board-ui.md` "Remembered answers"),
  one reprompt on an illegal answer, then the safe default; errors and a
  reached budget put the seat on autopilot, loudly. Its reasons stream as
  `ai.thought`, which nobody at the table, watching or reading a share
  link sees until the game is over (the reasons can name its hand), and
  its picks are `hidden` like another person's (`spectate.md`, #123); usage goes to the ledger per call, and the seat's own
  `<user>_llm.jsonl` in the game dir records each call and each answered
  question with both clocks — the model round trip and what the engine
  waited for (`app-health.md` "The pilot log").
- **XMage AI (free)** — a `ComputerPlayer7` seat (`SeatCpu`, "Think time" below) in the engine with the
  chosen deck: no gameplan, pilot or ledger entry. API:
  `opponents[].cpu: true`, and it is the default for any seat that doesn't
  say otherwise (LLM pilots are opt-in per seat) — the app
  calls it "Standard" (first and selected, on a random precon) and an LLM
  pilot "LLM pilot" — a name for what it is, not how well it plays, since
  only golden decks carry a reviewed gameplan — with XMage and the model
  named on hover; lobby "Quick
  game" = random precon vs a CPU seat. Mixed tables (LLM + CPU) work. The CPU's choices are engine-side
  (no callback), so they show as log actions, not `decision.taken` — and
  can't be replayed, so such a game pauses and resumes from the engine's
  saved board instead (`save-resume.md` "Snapshots"); at that resume the
  CPU's seat can be handed to an LLM pilot (`POST …/resume?opponent=llm`).

Without an LLM provider key every opponent is coerced to the CPU pilot
(`models.OpponentIn`) — see `game-runtime.md` § Features.

## Your own deck as the opponent's (2026-09-25)

An AI seat can play one of *your* decks — the list you built, a variant
you saved, a friend's list you pasted — so "how does my deck play against
itself, or against the tuned-up version" is one pick, not a detour through
the registry. `OpponentIn.deck_id` (`POST /api/games`) and a table AI
seat's `{kind: "deck", deck_id}` (`POST /api/tables/{code}/ai`) are a
fifth kind beside precon, registry deck, bracket and random; the wizard's
Opponents step has "Your decks…" and the pod table's host controls a deck
select for the next AI seat. **Mirror** is a choice on that Opponents
step (owner decision, 2026-09-28): when your seat is one of your decks,
each opponent seat offers Mirror beside "Your decks…" — the same deck in
that seat, under whichever pilot the seat has. It was a button on the
Decks tab's deck card before, which put a game-setup decision on the
building tab; playing against yourself is a way to set up a game, so it
lives with the other opponent choices.

- **The seat's path is your seat's.** `routes.games.engine_dck` is the one
  set of checks — unresolved names, engine-unsupported cards, no
  commander, each a 422 with the same words — and the same `.dck` writer
  with the chosen printings, for the human seat and the opponent alike.
  Nothing new reaches the engine. `resolve_ai_deck` takes the caller's
  identity and resolves the id through `own_deck`, so a table start
  (host-only, like adding the seat) resolves the host's deck and a deck
  deleted since is a 404 that reopens the table.
- **"A version of your deck" is another deck.** No fork concept in the
  game: **Duplicate** in the editor saves the list, plan and Considering
  under a new id and opens it; edit the copy, then pick it for the seat.
- **The record carries the list as played.** `seat.joined` carries
  `deck_id` as provenance only: the `.dck` is in the game dir and the plan
  is on the stream (`ai.gameplan`), so a resume (`game.py`) rebuilds the
  seat from those, and a deck edited or deleted after the game changes
  nothing about it. A mirror reads as two seats: yours under your name,
  the AI's under the commander's, as any AI seat is labelled.
- **Privacy.** An AI seat playing your deck in a public game shows the
  list the way any AI seat's deck shows — the same exposure as sitting
  down with it yourself; no new rule.
- **Not deck generation.** The player supplies the list; the only
  generated thing is the plan, which the pilot generates for any list it
  has none for (below), and which the player can now write themselves
  (`decks.md` "Gameplan").

## Think time (2026-09-22, report `bea1272d66`)

The XMage CPU seat is `SeatCpu` (`engine.md` "The CPU's think"): it thinks
at its main phases and combat steps, one simulation each, bounded by a cap.
The product sends **skill 1** (a search 4 actions deep), a cap per think
that is the table's **CPU speed** (below; Quick's 2 s by default, 3 s
when these numbers were measured) and an **8 s ceiling** per window —
once the CPUs have spent 8 s thinking since a person last answered, each
think gets what is left, at least 1 s (`xmage_game.py` `CPU_SKILL`,
`CPU_WINDOW_SECS`, `seats.CPU_SPEEDS`, recorded on `game.created` as
`cpu`). Until then it was skill 6: depth 6 and 3 s a point, an 18 s cap,
and three CPUs a window.
Weaker play is accepted: play strength is not the goal (`AGENTS.md`).
Since 2026-09-28 (report `a374dd040c`) a pass the driver gives for the
person — a "Pass until…" hold's, a routine window it skips — is `held`
and doesn't restart the window, and a CPU passes a run of an opponent's
identical triggers after thinking about the first (`engine.md` "The CPU's
think": the memo).

Why, measured on a dev box pinned to four cores (`taskset`) with the Fly
heap (1,536 MB): a 4-player Commander game against three random-precon
CPUs, driven by the headless client with a seat that answers every question
after 3 s at random, to turn 35–37 — before on `pin/2026-09-20a` (the
investigation of the report, 2026-09-22), after on this pin, two games
each (after: seeds 1 and 2; the second spent turns 21–29 at a 25 % CPU
quota, shared-cpu-4x's baseline, through a systemd scope):

| | before: skill 6, 18 s cap, a snapshot at every stop | after: skill 1, 3 s cap, 8 s ceiling, debounced snapshot |
|---|---|---|
| CPU thinks a game | 447–599; p50 10–80 ms, p90 0.7–1.4 s; 4–9 at the cap, ~45 % of 322–353 s thinking | 436–501; p50 17–21 ms, p90 0.4–3.0 s; 20–88 at the cap, 113–281 s thinking |
| all the CPUs' thinking between two questions to the person | not measured (up to 3 × 18 s) | max 4.8 s, p90 0.3 s |
| time that is neither the person answering nor a CPU think | 242 s (6.7 s a turn; 23 s with snapshots off) | 20–42 s (0.5–1.1 s a turn), snapshots on |
| wait after an answer, next question in the same turn | p90 0.8 s, max 9 s | p90 0.1–0.2 s, max 2.1–3.2 s |
| wait for CPU turns (answer → next question, per CPU turn it spanned) | p90 33–35 s, max 36–47 s | p90 8.7–17 s, max 9.4–23 s |
| at a 25 % CPU quota | 7 of 16 thinks at the 18 s cap (p50 14.4 s), 54 s a window; a write 1.68 s a MB | 14 of 135 thinks at the 3 s cap (p50 0.19 s); longest window 4.0 s (p90 3.1 s); 19 of 20 snapshot writes aborted by an answer |

The same-turn row is the report's complaint ("pass, 2.5 s → 59.8 s"
inside the reporter's own main phase): a snapshot write under the answer
lock at every stop, then up to three 18 s thinks. The throttled box now
loses snapshot freshness instead of the table's time — since
[#26](https://github.com/narfman0/fullpod/issues/26) at most a minute of
it (a write is held for an answer once the file is that old), and the
file is a quarter of the size without the CPUs' search trees, 26–32 ms a
write on a free core (`save-resume.md` "Snapshots": "How often, and how
big").

What it does not change: a CPU's own turn is several windows (both mains,
attackers, blockers, and each opponent's response at each), so a round of
three CPU turns late in a game is still up to a minute of thinking on a
big board, a few seconds per think. The perf records say which seat and
which step (`engine.md` "Perf records"); the CPU speed below is how a
table that finds that too slow says so, mid-game.

## CPU speed (2026-09-29, [#8](https://github.com/narfman0/fullpod/issues/8))

One setting per table for how long its XMage-AI seats think: **Quick**
(2 s a think, the default), **Normal** (4 s) or **Patient** (8 s) —
`seats.CPU_SPEEDS`, `rules.cpu_speed`. It is labelled as speed, not
difficulty, on purpose: a longer think sometimes finds a better line, but
play strength is not what the product tunes or promises (`AGENTS.md`), and
"my opponents take too long" → Quick is the one thing a person needs to
know. Of the shapes the proposal weighed (the issue has them), this is
the one people can predict and change; an automatic budget, a per-turn
budget and difficulty presets were not built.

- **Where it is set.** The wizard's Opponents step and the pod table's
  rules (the host's, read-only for guests) show a "CPU speed" row
  whenever a seat is XMage's AI (`TableRules.tsx`); it travels as
  `GameCreate.rules.cpu_speed` / the table record's rules, like the other
  table rules (`game-runtime.md` "Table rules"). `create_game` gives each
  `cpu` seat its `max_think_secs`, and `game.created` records it in
  `rules` and in `cpu`.
- **Changed mid-game.** The host (seat "You", the creator, or the owner)
  has a "CPUs" select in the game header while a CPU seat is at the
  table, and while a CPU is thinking (`engine.busy`) the waiting bar
  offers **Faster CPUs** — Quick in one tap — unless the table is already
  Quick. Both are `POST /api/games/{id}/cpu-speed`: `XMageGame.set_cpu_speed`
  sends `set {seat, max_think_secs}` for every CPU seat (never an LLM
  pilot's), then the stream gets `rules.changed {cpu_speed, by}` and a
  log line ("Jon set the CPUs to Quick (2 s a think)"), so the log and the
  replay show when it changed. The engine applies it from each CPU's next
  think; a think already running finishes under the cap it started with.
  A change before the engine game exists is kept and sent right after
  `create_game`. Choosing the speed already in force records nothing.
- **Kept across the game's life.** Rollback and take-back keep the live
  CPU player, so the cap survives them. A resume reads the rules off the
  record — `game.created.rules` with each `rules.changed` laid over it
  (`game.record_rules`) — and hands them to the new driver, whose
  `create_game` seat specs carry the cap; on a saved-board resume the
  engine's `adopt` re-applies the spec over the value in the file
  (`engine.md` "The CPU's think"). The resume passes the table's other
  rules back too, so a replayed record is replayed under the mulligan and
  first-player rules it was played with.
- **What it doesn't do.** The window ceiling (8 s) is not a setting and
  holds at every speed, so Patient mostly lengthens the first think in a
  window: a 4-player window at Patient is at most 8 + 1 + 1 s of
  thinking. The search depth stays skill 1 (`SeatCpu.setMaxDepth` has no
  socket command). The simulation pool is shared by every game on the
  box, and time a think waits in its queue counts against the cap, so on
  a busy box Quick is quicker but not 2 s. A paused game can't be
  changed (409): it resumes at the speed it had, and the host changes it
  once it is back. A game with no CPU seat takes the request and records
  it, telling the engine nothing (`seats: 0`); the controls are not
  shown there. Whether Quick is enough on the box is what the
  `table_window` and `cpu_think` perf records say; a per-turn budget in
  `SeatCpu` is the next step if Quick windows still run long.

## Gameplans

`gameplan.py`: one call per decklist (the `gameplan` tier: Sonnet; cached in the gameplans
store by decklist hash and commander, scoped by `GAMEPLAN_VERSION`, currently 4; a golden
deck or a bundled precon instead carries a reviewed plan, and generates nothing)
produces a ~900-word plan with fixed sections: identity, win conditions,
key pieces, mulligan guide, sequencing by turn, tutor targets,
interaction, don'ts. Accuracy rules: cite only listed cards, never claim a
combo unless every piece is listed and the printed text supports it,
prefer fewer correct instructions. The driver appends the plan to the
pilot's default prompt as `--system-prompt`, so it sits in the prompt-cache
prefix; an `ai.gameplan` event carries it in the stream. Generation
failure is an `error` event ("gameplan unavailable", the provider's words
only in the server log) and the game plays on. A plan the driver writes
for a seat is the game creator's call, charged and counted as theirs
(`credits.md` "Who pays"). Generated decks get
theirs at creation.

**Every bundled precon carries a reviewed plan** (2026-10-04):
`server/data/precon-gameplans/<precon id>.md`, with `<id>.json` beside it
(deck name, commanders, the model that drafted it, `gameplan_version`,
and `gameplan_hash` — `decklist_hash` of the list it was reviewed
against). `PreconStore.get` puts the plan on the record as `gameplan` /
`gameplan_hash` while that hash matches the precon's current list, so
every path that seats a precon — a picked one, a random one, a table
seat — reaches `_prepare_gameplan` with the plan already there. A list
changed by `precon_sync` drops its plan back to generating, and
`test_every_bundled_precon_has_its_reviewed_plan` fails until the plan
is reviewed again; it also fails on a plan with no precon.

How the plans were made (the first 143 on 2026-10-04, the 17 that 1.4.62 unlocked on 2026-10-05, the four that 1.4.63 unlocked on 2026-11-27, the one that 1.4.64 unlocked on 2026-12-30): each was drafted by the `gameplan` tier (Sonnet,
v3 prompt, v4 for the last one, cache bypassed), read against the full oracle text of its
list by three independent reviewers — card accuracy, interactions and
rules, coherence and usefulness to the pilot — corrected by a fixer that
checked every finding against the text and applied only those that held,
then accepted by a fresh verifier that re-checked every claim; a rejected
plan went back to a fixer with the verifier's list until accepted. The
review was agents, not a person: a fresh draft averaged ~15 factual
errors (abilities misread, sorcery-speed cards "held up", combos that
don't work, live wins written off), and that is the failure the pass
removed. Plans of the old cache that predate this are still in a box's
`gameplans` store but no precon seat reads them.

The four of 2026-11-27 showed where much of a draft's error comes from.
`build_prompt` gives the model each card's oracle text cut at 260
characters and the commander as one more line of the list, so the
drafts wrote off what the cut hid (Jace, Multiverse Architect's −3,
the engine of his deck, reaches the model as "−3: Exile another
target …") and one named the wrong
commander (Marvo for Revenant Recon, whose commander is Mirko). The
reviewers, the fixer and the verifier read the full text with
power/toughness and loyalty and the commander named, which is why the
reviewed plans do not share the fault. The reviewers reported 12 to 21
findings a plan each, and all four corrected plans were accepted on the
first verification.

**What the model reads, since v4** (2026-11-27, #98), for the plans that
are generated — a player's own deck from the builder or at a seat, a
generated deck: `build_prompt` gives it what the reviewers had.
- **Every card's whole oracle text.** The cut was not a corner case:
  across the 164 bundled precons a list had a median of 10 cards cut (one
  list had none), 1,190 of their 6,026 distinct cards, and in 84 of the
  164 the commander's own text was among them.
- **Every face of a card that has more than one**, each under its own name,
  cost and type (`CardIndex.whole`). `get` answers such a card with one
  face — an adventure's creature without its spell, the first half of a
  split card, a front without its back — which hid the rest as the cut did.
  104 of the 6,026 cards, in 52 of the 164 lists.
- **Power/toughness and loyalty** after the type line, `(4/3)`,
  `(loyalty 4)`, from the card index (schema v6, `decks.md` "Card index").
- **The commander**, named above the list and its line marked
  `[COMMANDER]`, with a line in the system prompt saying what the mark
  means. Callers pass it (`mats.dck_commanders` for a seat's `SB:` lines,
  `Deck.commander_names` from the builder), and it is part of the cache
  key (`deck_hash(entries, commanders)`): the same hundred cards under
  another of their legends get their own plan.

The prompt's list grows by a median of 5% (16.1k to 16.9k characters); the
largest, a list with 47 two-faced cards, by 68% to 29k. One draft each of
two of the four precons with the v4 prompt cost $0.054 and $0.058 (8.5–8.9k
tokens in, 3.6–4.1k out, most of the out being thinking) against the $0.05
`credits.ESTIMATE_USD["gameplan"]` quotes; the input the change adds is
about a tenth of a cent of that, so the estimate was already a little low
and is left as it was. Those two drafts named Mirko as the commander and
planned around his end-step return, and put Jace's −3 among the win
conditions, where the v3 drafts of the same lists had done neither. That
is one draft a list and nobody reviewed them: a first read finds the −3
said to "sacrifice" what it exiles, and nothing here measures how many of
a draft's errors are gone. Fuller input removes one cause of error, not
the need for the review.

A plan already on a deck stays: `Deck.gameplan` is the player's text and
the version does not date it. Generate on such a deck is a new call (the
v3 cache entry is under another key), and a seat whose deck carries no
plan generates a v4 one the first time it is seated.

**A plan that comes with the deck wins over the cache** and generates
nothing: a golden deck's reviewed plan (`golden-decks.md`), a resumed
seat's plan read back off the stream, and — since 2026-09-25 — the plan a
player wrote or generated onto one of their own decks (`Deck.gameplan`,
`decks.md` "Gameplan"), which `resolve_ai_deck` puts on the seat spec as
`gameplan` / `gameplan_hash` the way `as_engine_deck` does for a golden
deck. Only `_prepare_gameplan`'s miss path calls the model.
`POST /api/decks/{id}/gameplan` is the same `get_or_generate` from the
deckbuilder — a list already planned is free, a new list is one Sonnet
call charged to the account (`credits.ESTIMATE_USD["gameplan"]`, the
ledger row carries the user) — and the first place a player's own action
spends a `gameplan` call. The plan gate and budget gate run before it,
then the per-account count (2026-10-05, #66): ten new plans in any hour,
the eleventh a `429` the deckbuilder shows as the sentence ("That's a lot
of generated gameplans in an hour…"); a list already planned is free and is
not counted, and the owner is exempt (`FULLPOD_USER_GENERATIONS_PER_HOUR`,
`credits.md` "How often").

## Generated decks by bracket

`deck_gen.py` + `GET /api/ai-decks`:

1. Commander: given, or a random popular legend.
2. Candidate pool: colour identity, bracket rules, XMage-implemented cards
   only (93 of the top 6k EDHREC cards are not in the engine).
3. Draft: the model picks 63 nonland + utility lands from the pool.
4. Assemble (server, deterministic): drop hallucinated names, enforce the
   game-changer budget (GC lands like Ancient Tomb count), enforce the
   tutor cap (bracket 1: one, bracket 2: three), keep non-GC fast mana
   (Mana Vault, Moxen, rituals, Ancient Tomb…) out of brackets 1–2, fill
   by popularity, basics by pip weight.
5. Validate, estimate the bracket, generate the gameplan, persist
   (`AIDeckStore`; record = name, commander, bracket, archetype, colours,
   model, estimate, cards, `.dck`, gameplan hash).

Generation left the product on 2026-09-16 (`golden-decks.md`): the panel,
the on-the-fly draft and `POST /api/ai-decks` are gone; `DELETE
/api/ai-decks/{id}` and the lobby × that called it followed on 2026-09-20,
because nothing should remove a deck everybody is served from a browse list.
What is left is read-only, and `deck_gen` is the authoring CLI that writes a
candidate into `server/data/golden` for review. An AI seat's `{bracket}`
serves a golden deck first and then one of these, and an empty bracket is an
error rather than a two-minute draft. The registry holds nine reviewed decks
at brackets 2–4 since 2026-09-30 (`golden-decks.md` "What is in it"); the
decks generated before the decision are still listed, still playable, and
the fallback only where a golden bracket is empty.

Known limits: bracket 5 is "bracket 4 with more game changers" (real cEDH
needs combo knowledge); bracket 3 drafts skew "stapley" (top-200 EDHREC
down-weighting is open). A stored bracket estimate is no longer one of
them: it carries the rules' version and a deck is re-estimated on load when
the rules have moved on (`docs/decks.md` "Bracket estimate").

## Precons

All 139 bundled Commander precons (`server/data/precons`, written by
`precon_sync` from MTGJSON — `decks.md` "Precons") are listed with their
commander(s) on `SB:` lines, so a precon seat's command zone is filled
by the file itself; the store no longer infers anything.

## Names

Engine usernames are per game and unique (`AI1-<gid>`, `You-<gid>`…);
two concurrent logins with the same name kick each other off the shared
engine. Users never see them: `game.created` carries `seat_labels` and a
`display` map, and `EventStream.rewrite` (`make_prettifier`) replaces
engine usernames in every string of every event (log lines, decision
messages/options/refs, board player names, results) before it is stored —
only the `display` / `seat_people` / `seat_users` maps keep the raw
names, and so do the keys of a map (a commander's `damage_dealt`), which the
rewrite does not touch. An AI seat is labelled by its commander (else deck
name), CPU seats get "(CPU)". Test oracle: a whole game's stream contains
no `-[0-9a-f]{4}` suffix outside those.

**A label is unique within a game** (`unique_labels`, 2026-09-23). It was
made so because downstream of the rewrite a label used to be a seat's
*identity* — a board player carried nothing else, so the client keyed the
ring on it, sent a target or an attack to it and looked mats and commander
damage up by it. The client now keys all of that on the seat id a board
player and a player option carry (`board-ui.md` "Seats are ids"), so the
label is only what people read; it stays unique because two seats with one
name are still one person to the table, and `goldens.py` still inverts
`seat_labels` by it. One layer down the engine host addresses a seat by
the same seat id (`pin/2026-10-01e`,
[#24](https://github.com/narfman0/fullpod/issues/24)): `create_game` gives
each seat its `id` beside its engine username, every verb and every reply
names the seat by the id, and a saved board records each player's, so a
resume matches players to seats by it (`engine.md` "The seat host",
`save-resume.md` "Snapshots"). The username is what XMage prints in its own
log and nothing else; two seats under one id or one name are refused
rather than the second overwriting the first. Nothing
about a commander, a precon or a typed player name is unique, so
`_assemble_seats` numbers the duplicates once, with every label in hand:
the host keeps the name they typed, then guests, then AI seats, and the second "Skrelv, Defector Mite"
is "Skrelv, Defector Mite 2 (CPU)". The number goes **before** a trailing
parenthetical, never after: the client reads the turn line
`— Turn N (name) —` only as far as the first `)` (`rounds.ts` TURN_LINE),
so "… (CPU) 2" would read there exactly as seat 1 does.

Found by report `fe89b4428f` — a pod with the same opponent deck in two
seats gave both the same label, which is one React key, so every time the
reporter opened a seat up close the other one's board was stranded in the
DOM (seven boards on screen). A stream already recorded keeps its labels:
this makes new games right, and the client keys seats by id so a label
collision is only a name again (`board-ui.md` "Seats are ids"). The engine
host still addresses seats by username
([#24](https://github.com/narfman0/fullpod/issues/24), the engine half).

## Pilot error visibility

The pilot's error path is "pass priority", so a broken pilot looks like a
passive player. Root cause of the 2026-09-14 "AI never plays" incident: the
native Anthropic adapter put `cache_control` inside `tool_result.content`,
the API returned 400 on every call, and the AI passed all game. Fixed in
the fork (marker on the `tool_result` block; regression test). Decision:
pilot `llm_error` events are surfaced in the game log (first failure, then
every 10th — a fixed "LLM error #n — the model call failed"; the
provider's own words stay in the seat's `<user>_llm.jsonl` and the server
log, because the stream is public and an error body can name the account
or the key, #125) and `permanent_llm_failure` / `auto_pilot_mode` are always
shown, so silent passing cannot masquerade as bad play. Measured after the
fix: 93 calls, 0 errors, 84/93 prompt-cache hits.
