# Save / resume a game in progress — investigation (2026-09-15)

## As built (2026-09-17)

A record is the seed plus every decision with its response
(`server_game_events.jsonl`, written by the engine's collector). Pause
keeps it; resume creates a new game on the engine with the same seed and
decklists and `replay_from` + `hold_through_seq`, and the engine's
`ReplayFeederCollector` answers the recorded decisions itself while no
seat sees a question at or below the hold; `replay_status.json` reports
progress and any divergence, which pauses the game read-only with the
reason. Proven on the one-JVM engine: a game paused at turn 3 resumed
with 29 decisions replayed and played on with no errors. CPU seats are
not resumable (their moves are engine-internal and unrecorded). Across an
engine pin a game is replayed and checks itself as it goes ("Across an
engine pin", at the end; until 2026-10-01 the pin had to match). The rest of this file
is the investigation and the phases that got here, on the previous
engine's plumbing (bridges, an observer) — the mechanism is the same.

Since 2026-10-01 every game also keeps a saved board, and a resume loads
it whole when it is there; the replay above is the fallback for a game
without one, and what goldens, undo and reports use ("Snapshots", "Every
game"). CPU seats are resumable from the board.

A game whose engine thread dies is paused the same way, never ended: the
driver stops with the engine's reason on the stream and no
`game.finished` (`game-runtime.md` "A stalled engine socket", "The game
thread dies"), so History offers Resume when the rules below allow it.

Question: can a Full Pod game be put down and picked up later (or survive a
server restart)?

## What we persist today

- Our **event stream** (`~/.fullpod/games/<id>/events.jsonl`): every
  engine message, board snapshot on the human's priority, every decision
  asked and taken (both seats), the AI gameplans. Enough to **replay** the
  game as a log and to **reconnect** to a live game (`?since=`), not to
  resume the engine.
- The engine's own event log (`server_game_events.jsonl`, written by the
  observer): turn changes, actions, every decision with its response, and
  `game_end`.
- Decklists (`.dck`), the AI system prompts, the pilot's LLM trace.

The **engine state** lives in the XMage server JVM; the per-game JVMs
(observer, bridges, pilot) die with the server. Today a dev restart aborts
every game ("Server shut down (dev restart)").

## What XMage has

1. **`GameController.saveGame()`** (Mage.Server) — writes
   `saved/<gameId>.game`: gzip + Java serialization of the `Game` object
   followed by its `GameStates` (the per-priority snapshots used for
   rollback). Reachable via `GameManagerImpl.saveGame(gameId)`. Gated by
   `saveGameActivated` in `config.xml` (default `false`, comment: "not
   working correctly yet").
2. **`GameReplay`** — `loadGame()` reads that file back into a `Game` and
   steps through the saved `GameStates` for *viewing*. The class header
   says "Replay system, outdated and not used. TODO: delete". There is no
   path that puts a loaded `Game` back under a live `GameController` with
   players attached — i.e. no engine-side **resume**.
3. **Rollback / bookmarks** (`GameImpl.bookmarkState/restoreState`,
   `GameStates.rollback`) — in-JVM undo within a running game. This is the
   mechanism behind XMage's "rollback turn" and is what our own undo task
   will use; it does not survive the JVM.
4. **`RandomUtil.setSeed(long)`** — the engine's single RNG is seedable.
   Shuffles, coin flips and random choices go through it (`RandomUtil`),
   so a game with a known seed and the same decklists and the same decision
   sequence is reproducible.

## Two viable routes

### A. Serialize the engine (extend XMage's saveGame)
- Turn on `saveGameActivated`, call `saveGame()` at every human priority
  stop (or on Leave), and add a **resume** path in the server: deserialize
  the `Game`, create a table with the same players, attach a fresh
  `GameController` to the loaded game, re-seat the human bridge and the AI
  pilots (they reconnect by username), and continue from the saved
  priority.
- Pros: exact state, instant, no replay cost.
- Cons: real Java work in the server (a `GameController` constructor that
  takes an existing `Game`; player sessions/UUIDs must be re-bound); Java
  serialization is brittle across engine versions (a saved game from
  yesterday's build may not load after `make engine`); XMage's own comment
  says the save path "isn't working correctly yet" — expect deserialization
  edge cases (transient fields, listeners).

### B. Replay-based resume (seed + decisions)
- At game start: pick a seed, pass it to the engine (`RandomUtil.setSeed`
  needs a hook — a system property read in `Mage.Server` `Main`, or a
  per-game seed if the engine gains one), and record it in `game.created`.
- Resume = create a fresh table with the same decklists and seed, then
  feed the recorded decision sequence from `server_game_events.jsonl`
  (both seats: the human's answers and the AI's — the AI is replayed
  verbatim, not re-asked) through the bridges until the recorded sequence
  is exhausted; then hand control back to the human and the live pilot.
- Pros: reuses exactly what we already persist; robust to engine rebuilds
  as long as card implementations don't change behaviour; also gives
  **spectate/replay** and **undo-to-any-point** for free.
- Cons: replay time grows with the game (fast — no LLM calls, no human
  waits; hundreds of decisions replay in seconds); requires every random
  source to be seeded (XMage has one `RandomUtil`, but any `new Random()`
  in card code would break determinism — audit needed); the pilot's
  conversation context must be rebuilt (it already handles context resets
  via the state summary).

## Recommendation

Route **B** first. It needs only: a seed hook in the engine (small server
patch, or a `-Dxmage.rng.seed` read at startup — note the shared engine
serves many games, so the seed must be per-game: a `GameOptions` field
set by the observer's table creation), a "replay mode" in the human bridge
driver that answers decisions from a recorded list instead of the router,
and the same for the pilot (a `--replay-from` file). Everything else is
product: "Save & quit" writes nothing new (the stream is the save), a
**Resume** card in the lobby lists unfinished games (no `game.finished`),
and the setup spinner says "Replaying 214 decisions…".

Route A is worth a spike only if determinism turns out to be broken in
practice (a card using unseeded randomness) — then serialization is the
fallback for exactly those games.

## Not covered
- Resuming a game where the AI pilot's model changed mid-way (the plan is
  cached; fine).
- Multiplayer resume (pods): the same mechanism, with every human bridge
  in replay mode.

## Update (2026-09-15): route B on the shared engine

`RandomUtil` is one static `java.util.Random` **per JVM** (`Mage/src/main/
java/mage/util/RandomUtil.java`; `setSeed` reseeds it globally; the only
in-game use of `setSeed(42)` is the test-game path in `GameImpl`). Since
the always-hot design runs every game on one shared XMage server, a
per-game seed cannot be isolated: two overlapping games interleave draws
from the same generator, so a recorded game replays deterministically only
if no other game ran concurrently on that engine. Options, in order of
cost:

1. **Accept the constraint**: seed at game start and record it; resume
   works whenever the game was alone on the engine (the common case for a
   friends group), and is refused with a clear message otherwise (the
   server knows whether games overlapped).
2. **Per-game RNG in the engine**: patch `RandomUtil` to use a
   `ThreadLocal`/game-scoped `Random` looked up from the current game
   thread (XMage runs each game on its own thread — `SystemUtil.
   ensureRunInGameThread` exists), seeded from a `GameOptions` field the
   observer sets at table creation. Moderate engine patch; every
   `RandomUtil.*` caller stays unchanged. This is the real fix.
3. **Route A** (serialize the `Game`) is unaffected by the RNG question but
   remains the brittle option.

Recommendation stands (route B) with option 2 as its prerequisite. Undo
(engine rollback, shipped 2026-09-15) covers the in-session "take that
back" case; save/resume is now only about surviving restarts and pausing
games across days.

## Investigation (2026-09-16): what route B actually needs

Prompted by "put the phone down → the game is gone" (a Fly autostop killed
the engine; `game-runtime.md` Disconnect grace). Findings, against the code
as pinned today:

**Already there.**
- **Per-game seed** exists upstream: `GameOptions.gameSeed` → `RandomUtil.
  setSeed` at game init (`GameImpl.resolveGameSeed`), set through the
  observer's table command (`"gameSeed": N`, warm path) — Full Pod does
  **not** set it today (`players_config` carries no seed), so no game
  played so far is resumable. Setting and recording it is step one.
- **Every decision of every non-CPU seat is recorded** in the engine's own
  log (`server_game_events.jsonl`, `ServerGameEventLogCollector`): the
  query (type, message, choices) and the response — `uuid` responses as
  the **short id + name**, plus boolean / string / integer / manaType. A
  real game is ~250–520 decisions over 12–24 turns (measured on this box).
- **Short ids are deterministic by construction**: `ShortIdRegistry`'s
  documented invariant sorts by `(name, sequence)`, never by UUID, exactly
  so that scripted games replay ("p14" means the same Mountain every run).
  mage-bench's golden tests are seeded games driven by short-id scripts and
  compared byte-for-byte — the reproducibility we need, already exercised.
- **Unseeded randomness is absent from card code**: no `new Random()` /
  `Math.random()` in `Mage.Sets`; in core only `TokenRepository` (token art)
  and `JumpstartPoolGenerator`; in the server only session ids. The engine's
  45 `UUID.randomUUID()` sites are object identities, not RNG draws — a
  risk only where engine logic iterates a hash set of them with an
  order-dependent outcome (see risks).
- **Hooks for a feeder**: `GameController` fires `DataCollectorServices.
  onPlayerQuery(game, event, seq)` for every question and has private
  `sendDirectPlayer{UUID,String,Boolean,Integer,ManaType}(playerId, …)`
  that answer for a player without a client session.

**Not there, and not fixable by replay.**
- **CPU seats** (XMage's own AI): their choices never go through a query
  event, so they are not recorded, and `ComputerPlayer` simulations are
  time-bounded, so they would not repeat anyway. Games with a CPU seat
  ("Quick game") cannot be resumed by route B. LLM seats go through a
  bridge, i.e. a `HumanPlayer`, and are recorded in full.
- **The RNG is one static `Random` per JVM** (unchanged): two games
  overlapping on the shared engine interleave draws. Sequential games (one
  human, the normal case on the dev box) are fine; the server knows when
  games overlapped and must mark those non-resumable, until a game-scoped
  RNG lands (option 2 above).

**Experiment (2026-09-16).** The fork's `bolt_on_stack` golden scenario
(seeded, two bridges, ~30 scripted decisions by short id) run three times
on this box: the three engine event logs (55 lines each) differ **only**
in UUID-derived presentation — the order of `targets` lists in a query
(`p1, p2` vs `p2, p1`; a hash set of random UUIDs) and the `[ae3]` log
refs. Every decision, every response and every game action is identical.
So the game *state* reproduces under seed + short-id script; what does
not reproduce is anything keyed on a UUID or on a position in a list.
Consequences for the design: replay must match by **short id + name**,
never by option index (our own `decision.taken` ids like `idx:3` are
positions in a list whose order varies run to run — the engine log's
short ids are the replay key), and the divergence check must strip the
`[abc]` refs from log text before comparing.

### Design: engine-side replay feeder

Answer recorded decisions *inside the engine*, not through the bridges:

1. **Seed + provenance on every game** (Full Pod server): pass `gameSeed`
   in the table command, record it in `game.created` with the engine pin,
   the deck hashes and an `overlapped` flag. Also makes bug reports
   reproducible. No engine change.
2. **`ReplayFeeder` in `Mage.Server`** (fork): a table option
   (`replayFrom: <path to the old server_game_events.jsonl>`) loads the
   recorded decisions into per-player queues. On `onPlayerQuery` for player
   P: pop P's next record, check it matches (same `query_type`; the recorded
   short id resolves in this game's registry; recorded `game_action` text at
   the same seq equals the live one with `[abc]` refs stripped) and answer via a new public
   `GameController.replayResponse(playerId, response)`; on any mismatch,
   stop and report **divergence** (the game is then not resumable exactly —
   say so, don't play on silently). When the queues drain, emit
   `replay_done` into the event log.
3. **Bridge hold** (fork, small): `-Dxmage.bridge.holdUntilGameSeq=N` —
   the bridge joins, sees queries, but treats nothing as actionable until
   the game seq passes N (the last recorded decision). The LLM pilot polls
   the bridge and simply sees "nothing pending" until then; the human
   bridge likewise. No pilot changes.
4. **Resume in Full Pod** (`POST /api/games/{id}/resume`): refuse when the
   game has a CPU seat, overlapped another game, or was recorded on a
   different engine pin; otherwise rotate the old engine log aside, start
   observer + bridges + pilots exactly as a new game but with `replayFrom`
   and the hold, keep the **same game id and event stream** (append a
   `game.resumed` event; boards and decisions continue from there, so the
   client, the log, undo and replay need nothing new), and show "Replaying
   N decisions…" while the feeder runs — seconds at engine speed after the
   usual process boot.
5. **Park instead of abandon**: Leave stops the processes and keeps the
   game dir (today it aborts); a solo game nobody has touched for the grace
   period is parked the same way. History lists parked games with Resume.
   Several parked games per person is then free, one running at a time.
   This also makes Fly's autostop harmless: a parked game costs nothing and
   survives a stop.

Order: 1 now (cheap, and every game after it is a candidate), then a
resume test in the fork's golden style (play N scripted decisions, kill
the server, resume from the log, compare the export) before any product
UI — that test is the determinism proof for long games, which the goldens
only give for short ones.

### Risks, honestly

- **Hash-order determinism.** The one thing the goldens can't promise for
  a 20-turn game: engine code that iterates `Set<UUID>`/`HashMap<UUID,…>`
  where the order changes an outcome the player isn't asked about. The
  feeder's per-decision divergence check turns this from a silent wrong
  game into a refused resume; how often it fires is the number to measure
  before promising "pause and come back" in the UI.
- **Engine rebuilds** change card behaviour: resume across pins is refused
  (strict) rather than attempted.
- **Route A** (serialize the `Game`) stays the fallback for exactly the
  games the feeder refuses; still brittle, still unproven upstream.

## Phase 1 landed (2026-09-16): seed, provenance, and the resume model

Every game created through the warm observer is seeded (`gameSeed` in the
table command; a cold-spawned observer can't take one, and the record then
says `seed: null`). `game.created` carries `seed`, `engine` (`xmage`
version + fork `pin`), `deck_hashes` per seat (sha256 of the `.dck` the
engine loaded) and `cpu_seats`; `GameRegistry.create` appended
`game.overlapped` to every stream involved when games ran concurrently
(until phase 7 below; old records keep the mark and stay read-only).

`history.resume_state` puts every game in exactly one state — **running**,
**paused** (resumable, or read-only with a reason), **ended** — and
`GET /api/games` / `GET /api/games/{id}` carry it as `resume: {state,
resumable, reason, why}`. Read-only reasons, in reporting order:
`unseeded`, `cpu_seat`, `overlapped`, `engine_changed`; each has a
one-line explanation the lobby shows under the game. Product limits are
therefore part of the record, not a surprise at resume time.

## Phases 2–3 landed (2026-09-16): the feeder, the hold, the route

**Engine (fork).** `ReplayScript` reads a recorded `server_game_events.jsonl`
back as per-player decision queues (matched by player name and query type,
answered by the recorded short id / value) plus the game log with `[abc]`
refs stripped. `ReplayFeederCollector` (a `DataCollector`, always on, no-op
without `GameOptions.replayFrom`) answers every query from the queues
through `Player.setResponse*` on its own thread (the query fires on the
game thread *before* it waits, and `HumanPlayer.setResponse*` blocks until
the wait opens), reporting each answer to the collectors first so the new
record is complete and a resumed game is itself resumable. Recorded player
names map to live ones by position in name order (a bridge pool hands out
fresh usernames; player short ids were assigned in that same order). Every
mismatch — query type, an id that doesn't resolve, a log line that differs
— is a divergence: feeding stops and `<gameLogDir>/replay_status.json`
says why. `replayFrom` rides the observer's table command like `gameSeed`.
The bridge holds through the last recorded seq (`hold_for_replay` MCP tool
for pooled bridges, `-Dxmage.bridge.holdThroughGameSeq` for cold ones):
held queries still project state (the state log continues) but never
become a pending action, so neither the human loop nor an LLM pilot acts
until the record runs out.

**Server.** `GameRegistry.resume(id)` loads the existing stream
(`EventStream.load`, seqs continue), rotates the engine log aside as the
record, rotates old state logs, rebuilds seats from `game.created` +
`seat.joined` + the `.dck` files, carries each AI seat's gameplan back from
its `ai.gameplan` event (so a resumed pilot plays the plan it was playing,
and a golden deck's reviewed plan is not regenerated — `golden-decks.md`),
and starts `XMageGame` in resume mode:
same seed, `game.resumed` (new usernames → same labels) instead of
`game.created`, `hold_for_replay` on every bridge before joining,
`replayFrom` on the table, engine events and boards with seq ≤ the hold
suppressed (the stream already has them), and `_watch_replay` turning
`replay_status.json` into "Replaying decisions… n/N" log lines, "Resumed —
replayed N decisions", or `game.resume_failed` + an error (the game ends
without `game.finished`, so it stays paused and read-only with reason
`diverged`). `POST /api/games/{id}/resume` refuses with the model's reason
unless resumable (and, until phase 7, while any other game ran). Tables are
`table` (read-only) until every human seat can be rebuilt.

**Client.** History shows paused games as "paused" with a Resume button or
"read-only" with the reason under the row; a refused resume shows the
server's reason inline. In the game, `game.resumed` folds into the label
maps and the waiting line reads the replay progress.

**Verified (2026-09-16)** with `server/tests/e2e/resume.py`: a Haiku game
played to turn 3 (7 human decisions, 62 stream events), the server
SIGKILLed, a new server: the game classified `paused · resumable`, `POST
…/resume` replayed all 19 recorded decisions in 1.5 s with no divergence
("Replaying decisions… 12/19" → "Resumed — replayed 19 decisions."), and
live play continued to turn 5. The new engine record held 38 decisions,
the first 19 identical to the original — a resumed game is itself
resumable. One lesson from the first attempt: live log lines are HTML and
carry the new usernames; the divergence check normalises both the way the
record does (Jsoup text, refs stripped, usernames mapped by name order).

## Phase 4 landed (2026-09-16): pause instead of leave

`POST /api/games/{id}/pause` (`GameRegistry.pause`) parks a running game:
its processes stop, its record stays, and `game.parked` — no
`game.finished` — puts it in the paused state; History offers Resume. A
game whose provenance could never be resumed (unseeded, XMage-AI seat,
table, overlapped) is left instead (ended) and the response says why:
"paused forever" would be a lie. The solo abandon window now parks a
resumable game instead of aborting it ("Paused — nobody came back"), so a
phone put down for an hour costs nothing and loses nothing; a game that
can't be resumed is still abandoned as before. `DELETE /api/games/{id}`
stays "leave for good". The game header shows **Pause** only when the
stream says the game is pausable (same rule as the server, read from
`game.created` and the absence of `game.overlapped`/`game.resume_failed`)
next to **Leave game**.

## Phase 5 landed (2026-09-16): tables resume

`GameRegistry.resume` rebuilds every human seat, not just the host's: each
guest's decklist is `guest<N>.dck` in the game dir (written at creation),
their name and person come from `game.created` (`seat_labels`,
`seat_people`), their deck name from `seat.joined`. Seat order is the
creation order, so the bridges are acquired in the same order and the
engine's name-order mapping lands each recorded player on the same seat
(`WarmPool._tag` is monotone and zero-padded for exactly this; bridges are
handed out FIFO). The `table` read-only reason is gone; the abandon window
parks any resumable game, table or solo. A guest can see and resume the
paused game (`history_visible` admits everyone in `seat_people`), and the
table's join page still routes them to the same game id when it is running
again. A missing guest deck refuses the resume with a plain message. Resuming
is for the game's own people only — the owner, the creator and everyone in
`seat_people`; a stranger who can read a public game gets 404 from the
resume route, and the game's LLM seats stay the creator's to pay for
(`credits.md` "Who pays"). A record from before owners were stamped (no
`owner`, no `seat_people`) was the box owner's — the only player then —
so it comes back owned by them with them in seat "You" (#123): a live
game with no owner used to seat any signed-in account as its host.

## Phase 6 (2026-09-16): the divergence survey, and what it found

`server/tests/e2e/resume_survey.py` pauses and resumes real games on this
box (headless client with `PLAY_LANDS` for every human seat; Haiku pilots
for AI seats; two-human tables are free) and records what the engine's
`replay_status.json` says. `resumed` / `diverged` counts are now in the
Health table and the daily digest (`health.metrics`), and "resume diverged"
is an anomaly reason, so the number keeps being measured after today.

Three things diverged; each is now a fork commit with a golden that fails
without it (`tests/test_golden_resume_from_record.py`: a game played whole,
the same game played halfway and conceded, and a third game resumed from
the half's record with both bridges polling from the start — decisions and
game log must equal the whole game's):

1. **The bridge hold never held.** `hold_for_replay` was set before
   `join_table`, and `join_table` builds a fresh callback handler — so the
   hold landed on the handler about to be discarded. Every bridge acted on
   the queries the feeder was answering; a stale bridge "pass" landing in
   the same `HumanPlayer` response as the feeder's UUID wins (boolean is
   checked first), and a two-human table diverged at the host's first land
   play after the resume. The solo e2e had passed by timing luck. The hold
   is now handler config the fresh handler inherits.
2. **Ability choices have no stable short id.** An ability is not a game
   object; the recorder assigned its id only at response time ("p29
   (null)"), so a Terramorphic Expanse activation at turn 7 could not be
   resolved on resume. The recorder now writes the ability's index and rule
   text; the feeder resolves ability queries by rule text, then index, then
   the only ability offered. Every other uuid choice is checked against the
   recorded name (same-name cards in a hash-ordered set get their ids in
   per-run order) and falls back to a same-name candidate the query offers.
3. **Turn order was join order.** With two or three AI seats the bridges'
   concurrent joins landed in a different order on resume, so the match's
   player list — the turn order, which XMage shuffles from the join order —
   and the mulligan order right after it differed from the record. The
   observer now reserves seats by player name in config order
   (`MatchOptions.seatNames`): `TableController.joinTable` seats a named
   joiner there and `MatchImpl.initGame` orders the players by it, so a
   pod's turn order is the config's for new games too (host, guests, AI
   seats in order), not a race.

Results after the fixes (pause at turn T, resume, play two more turns;
"replayed" is the feeder's fed/total; "live in" is from the resume request
to "Resumed — replayed N decisions"):

| scenario | paused at | replayed | live in | continued to |
|---|---|---|---|---|
| 2 humans, no AI | T4 | 25/25 | 11.4 s | T6 |
| solo vs 1 Haiku | T4 | 28/28 | 5.0 s | T6 |
| solo vs 1 Haiku | T7 | 55/55 | 6.5 s | T9 |
| solo vs 1 Haiku | T9 | 74/74 | 5.8 s | T11 |
| 2 humans + 1 Haiku | T5 | 57/57 | 8.1 s | T7 |
| 2 humans + 1 Haiku | T7 | 69/69 | 9.3 s | T9 |
| solo vs 2 Haiku | T5 | 55/55 | 7.1 s | T7 |
| solo vs 3 Haiku | T4 | 54/54 | 8.2 s | T6 |
| 2 humans + 2 Haiku | T5 | 69/69 | 8.9 s | T7 |

What "live in" is made of: engine process boot from the warm pool and the
join (most of it), then the feeder itself — 74 decisions in about 2 s.

Still open, and why the Health column matters: the survey plays lands and
passes, so it exercises mulligans, shuffles, land drops, the pilots' spells,
combat and triggers — not tutors into a long same-name list, split piles or
X costs, which the content fallback covers by design but no game here has
hit yet. Any divergence on `fullpod-dev` shows as a read-only game with
reason `diverged`, a "resume diverged" anomaly, and the engine's
`replay_status.json` in the game dir naming the seq and the two log lines.

## Phase 7 landed (2026-09-17): a generator per game

The last open phase: one `java.util.Random` per JVM meant two tables at
once ran fine but neither could be replayed from its seed, so
`GameRegistry.create` marked both `game.overlapped` (read-only for ever)
and `POST /api/games/{id}/resume` waited for an idle engine.

**Engine (fork, `pin/2026-09-17k`).** `RandomUtil` keeps its shared
generator and adds a thread-bound one: `bindThread(seed)` gives the calling
thread a `Random` of its own, and every static draw (`nextInt`, `nextBoolean`,
`getRandom()` for `Collections.shuffle`, …) reads the current thread's if
one is bound, else the shared one. `GameImpl.init` binds it where it used
to call `setSeed` — on the game thread, right before the first shuffle —
so a seeded game's shuffles, toss and coin flips come from its own stream
whatever else the JVM is doing; `GameHost` unbinds when the game thread
ends. Every caller is unchanged; unseeded games keep the shared generator
(`setSeed` reseeds whichever is current, so upstream's test path is
untouched). XMage's CPU player simulates on its own threads and so draws
from the shared one — a CPU game was never resumable, so nothing is lost,
and its simulations no longer perturb a seeded stream either. Proof: the
harness's `ConcurrentGamesTest` plays one seed alone and then again beside
a second game and compares the records line by line (decisions, actions,
turns and phases up to the stop turn; the `[abc]` refs and the offered
lists' order excluded); `test_goldens.py` replays two goldens through the
feeder at the same time on one engine.

**Server.** `game.overlapped` is no longer written; records that carry it
stay read-only with the same reason (worded as "before every game had its
own generator"). Resume no longer needs the engine to itself: a paused
game resumes while others run. The client's pause rule
(`useGameRecord`) still reads the old mark, which only old streams have.

What is still never resumable by replay: a game with an XMage-AI seat (its
choices are not query events — `cpu_seat`; since 2026-09-20 such a game
resumes from a snapshot instead, below), a game recorded unseeded, and one
whose replay diverged. One recorded on another engine pin was too, until
2026-10-01 ("Across an engine pin").

## Snapshots (2026-09-20): games with an XMage-AI seat

Replay can never bring back a game against XMage's own AI: `ComputerPlayer7`'s
choices are not query events (nothing records them) and its simulations are
time-bounded (`task.get(maxThink, SECONDS)` in `ComputerPlayer6`) and draw from
the shared generator on their own threads, so the same seed does not give the
same game. Recording the CPU at the `Player` interface and replaying it through
a scripted player was looked at again and set aside: ~40 decision methods to
intercept, the ability-identity problem the feeder already hit once, and every
game-thread RNG draw the CPU makes would have to be replayed *and* consumed to
keep the seeded stream aligned.

The tool XMage already has is the one rollback uses — **copy the state and
re-enter the turn loop** — and the seat engine (`engine.md`) took away what
made it brittle in the old server (tables, sessions, users to rebind). So a
game with a CPU seat is **snapshotted whole** and resumed from the file.

**Engine (fork, `pin/2026-09-20a`).** `mage.player.seat.Snapshot` writes the
`Game` with Java serialization (gzip; a version int first; written to a temp
file and moved into place), the way the XMage server's own `saveGame` did.
What makes the file resumable:

- `GameImpl.readObject` rebuilds the event sources, bookmarks and now the
  rollback copies, the loop check and (since XMage 1.4.64, which added it
  as a transient field) the queue of triggered mana abilities; the game seq
  and the short-id registry
  are serialized with the game (`ShortIdRegistry` is `Serializable`), so seqs
  and ids continue — a resumed board shows the same `p12`.
- `HumanPlayer` and `ComputerPlayer` rebuild their transient scratch on read
  (the response monitor; the AI's picked-cards and unpaid-mana lists).
- The card pool serializes: an audit of every card class (32,061; the
  harness's `SerialAudit` idea, a scratch run) found 12 that did not — plain
  functional interfaces holding lambdas (`ObjectModifier`, `PermanentModifier`,
  the token maker of `CreateXXTokenExiledEffectManaValueEffect`, the ability
  tweak of `GainAbilityWithAttachmentEffect`), two plain classes
  (`VillainousChoice`, `BeholdType`), and one lambda javac would not compile
  as serializable because it sat in a conditional expression. All now
  `Serializable`; the audit is clean.
- `GameImpl.resume()` → `Turn.resumePlay` → `Phase.resumeStep` continues from
  the state's turn, phase and step *part* (the turn-based action or the
  priority loop), which is why the policy below only writes at top-level
  questions.

`GameHost`'s policy (`create_game … snapshot: true`): after a **priority
question or a combat declaration** is delivered — the questions a re-entered
step asks again — a snapshot thread writes `<gameLogDir>/snapshot.bin` while
the game thread is parked in `HumanPlayer`, under a lock every answer (and
rollback, take-back, concede, end) takes too, so nothing can wake the game
thread mid-write. A question nested in a cast, a payment or a resolution is
never a snapshot point (it would resume a half-done action); nor is anything
before the first turn. Resume (`create_game … snapshot_from`) loads the file,
seats every player of the snapshot by its seat id — the file records each
player's beside the game (format 2, `pin/2026-10-01e`,
[#24](https://github.com/narfman0/fullpod/issues/24)); a format-1 file from
before has none and its players are seated by name, as they were saved,
then addressed by id like any other (two specs under one id or name, or two
saved players under one, are refused: both would be matched to one saved
board, and the every-player-has-a-seat check would still pass because the
player lost was never a key) — a `seat` spec over a CPU player
takes it over through `SeatPlayer(PlayerImpl)`, the copy constructor that
keeps the id, cards, life, counters and match player; a `cpu` spec over a seat
is refused — opens this session's record (`onGameStart`, which `game.start`
would have called) and `resume()`s on the game thread. The first question of
the resumed game is the one the snapshot was taken at, with the next seq. A
snapshot that fails to write is reported on every `next_decision` reply
(`snapshot_error`) and by the `snapshot` command; the driver puts it on the
stream once as an `error`, where Health counts it.

**The write never holds up an answer (2026-09-22, report `bea1272d66`).**
In a 4-player Commander game the file is 1.2–4.9 MB and took 0.45–2.3 s
on four free cores (1.68 s a MB at a 25 % CPU quota), and every answer
waited for the lock the write held — at every stop, the ones the server
auto-passes included (242 s of a 37-turn game against 23 s with snapshots
off). Two changes in `GameHost`: a question is written only when it is
**still open 1.5 s after it was asked** (`snapshot_debounce_ms`; the wait
is outside the lock), so an auto-pass or a quick answer never pays for a
write; and **any answer aborts a write in progress** — every answer,
rollback, take-back, concede and end moves a counter before asking for the
lock, the serializer's stream (`Snapshot.write`'s `Abortable`, checked at
every kilobyte it hands down) throws, the temp file is deleted and the
previous `snapshot.bin` stays. The file is therefore a few stops behind at
worst, which a resume accepts (it asks the question it was written at). A
person who answers every question between 1.5 s and the end of a write
gets no new file until the staleness bound below.
Every write and abort is a perf record (`engine.md` "Perf records").

**How often, and how big (2026-09-29, [#26](https://github.com/narfman0/fullpod/issues/26)).**
On `fullpod-dev` a 4-player game wrote 120 files by turn 25 (a question
held past 1.5 s is written each time), 1.25 MB between CPU thinks and
2.65 MB right after one. Three rules in `GameHost` now, and one field in
the fork:

- **At most one completed write every 20 s** (`snapshot_interval_ms`,
  wall clock since the last completed write). A resume needs a recent
  board, not every stop, and each write is CPU a throttled box spends;
  a question already in the file is never written again. A question
  asked inside the interval is not skipped but waits it out like the
  debounce, and is written when it ends if it is still open
  (`pin/2026-10-01c`, #25): the question a person walks away from is the
  board a park leaves, not the one up to 20 s before it. Any answer in
  the wait lets it go, and the next question waits instead.
- **A bound on staleness.** Once a write has been given up for an answer
  and the file is **60 s old** (`snapshot_stale_ms`, counted from the
  last completed write, or the start), the next write is **held**: an
  answer during it waits for it — an `answer_blocked` record by
  `snapshot`, the write's record says `held` — instead of aborting it. So
  a person who always answers mid-write (19 of 20 writes aborted at a
  25 % CPU quota, `ai-opponents.md` "Think time") gets a file at most a
  minute and a question behind, at the price of one wait of one write
  (tens of ms on a free core now; see below) a minute. Writing a copy in
  the background was set aside: `GameImpl`'s copy constructor leaves out
  the rollback copies and shares the short-id registry, so a copy is not
  the game a resume needs, and an abort costs nothing once writes are
  this small.
- **A write never starts at an answered question.** The seat's question
  is cleared only after the answer is sent, so for a moment an answered
  question still looked open, and a write queued behind another could
  start with the game thread already moving. Every answer, rollback,
  take-back, concede and end records the seq it woke the game thread from
  (`woke()`), and no write starts at that seq or before.
- **The CPU's search tree is not in the file.** `ComputerPlayer6.root`
  — the branch of full game copies a CPU keeps between thinks for
  `getNextAction` — is `transient` on the fork. It was most of every file
  and all of its growth. A CPU read back from a file has no tree and
  thinks afresh at its next action, as it does whenever the state has
  changed since its think, which costs nothing visible. The class keeps
  the `serialVersionUID` it had before (Java computes it from the field
  modifiers), so a board written with a tree still reads, and the tree is
  dropped on read — the foreign-process fixture below reads unchanged.
  `SeatPlayer` pins its id the same way (pin 2026-10-02a, #52). Java
  computes it from every non-private member, so one public method added
  for the mana prompt would have stranded every parked game's board. Its
  new fields are `transient`, set again at every payment.

Measured by the harness's size probe (`SnapshotResumeTest
#aFourPlayerBoardLeavesTheCpusSearchOut`): a 4-player Commander game —
a scripted seat on Heavenly Inferno against three CPUs on the precons at
skill 1 and a 3 s cap, seed 3 — written at the first question of every
turn and at every question after a CPU had thought, to turn 9 (where the
scripted seat's game ended), 40 writes on a free core:

| | before (pin `db4a730`) | after |
|---|---|---|
| file | 1.02–1.04 MB at 27 writes, 1.15–2.25 MB at the 13 right after a bigger think | 251–262 KB, flat |
| write | 205–542 ms | 26–32 ms |
| the CPUs' trees alone (gzip, serialized on their own) | 3.0–6.8 MB | 1.5–2.7 MB (kept in memory, not written) |

A 4× smaller file and an 8–15× faster write; the size no longer tracks
the last think, so the `fullpod-dev` curve (1.26 → 2.65 → … MB) should
flatten to its between-thinks floor and below. The probe fails if the
file names `SimulationNode2`; `-Dfullpod.sizeProbeTurns=N` plays further.

Harness for the cadence (`SnapshotResumeTest`): on a live bears duel
against the CPU, the harness's write probe (`GameHost.writeProbe`, a
package-private hook called at every buffer) stalls each write for its
first 2 s. An answer given mid-write goes through in ~20 ms and the
previous file stays byte for byte; with the stale limit at 0, the next
write is held, the answer waits for it (~2 s), the file is that
question's, and a fresh host resumes at it and plays on. With a 600 s
interval, 30 questions each held open 150 ms write once; with none,
every top-level question is written, each once.

Harness (`SnapshotResumeTest`): a bears duel vs the CPU paused at turn 5 —
82 KB, 19 ms to write — resumes in a fresh host at the same question with
the same board and ids and plays on three turns; the same with the CPU's seat
handed to a second scripted seat; a seat can't become the CPU, and every
player needs a seat. The whole harness suite passes with the answer lock in
place.

**The permanent exile survives another process (2026-09-29, report
`9f057f201a`, [#22](https://github.com/narfman0/fullpod/issues/22)).**
Upstream's `Exile` keyed its permanent zone by a UUID drawn at random once
per JVM; the key is serialized with the zone map and the static is not, so
a snapshot read by the next engine process — every CPU game parked across a
Fly autostop or a promotion — had its permanent exile under a key nobody
asked for, `getPermanentExile()` returned null, and the first exile with no
named zone (a cascade, Swords to Plowshares, a commander sent to exile)
threw a `NullPointerException` that XMage answered by restoring the start
of the step. The fork (`Exile`) now keys the zone by a constant UUID, and
`Exile.readObject` heals a board saved before the constant: when nothing is
under the key it moves the zone named `Permanent - Exile` there, cards and
zone order kept, or starts an empty one. The class's serial form is
unchanged (the new members are private), so a board from the previous pin
still reads. A resume across pins never loads a board (it replays, "Across
an engine pin"), so the heal is what old files and the harness fixture rely
on.
No other per-process static id sits in serialized state: the only other
`static final UUID … = UUID.randomUUID()` in the engine,
`SaveGameHistoryDataCollector.NO_TABLE_ID`, keys the collector's in-memory
directory map and is never saved.

Harness (`SnapshotResumeTest`): every other resume there happens in the JVM
that wrote the file, where the key always matched. A checked-in fixture,
`src/test/resources/snapshots/foreign_permanent_exile.bin` (82 KB, a
Paths-and-Plains deck against the bears at turn 2), was written by another
process with the permanent zone under its own key; the test resumes it with
both seats scripted, plays to turn 8 while Path to Exile sends bears to the
permanent exile, and asserts the zone is there and not empty, and that no
"Auto-restored … due game error" reached the log. A unit case round-trips an
`Exile` whose zone was moved to a random key, and one with no permanent zone
at all. The fixture is only as portable as the classes it names (most
serialized classes declare no `serialVersionUID`), so a pin refresh or a fork
commit that reshapes one breaks it with a message naming the fix:
`mvn test -pl Mage.Player.Seat -Dtest=SnapshotResumeTest#recordForeignFixture
-Dfullpod.recordForeignFixture=true` re-records it, moving the permanent
zone to a random key before the write so the file still tests the heal.
An upstream refresh runs that command itself when the unreadable fixture
is all the harness fails on (`engine-refresh.md`).

**Server.** Every game is created with `snapshot: true` (until 2026-10-01
only a game with a CPU seat, or one already resumed from a snapshot; "Every
game" below), recorded on `game.created` (`snapshot`). `history.summarize_game` reads whether
`snapshot.bin` exists (outside its cache — the file comes and goes without the
stream changing) and `resume_state` refuses a CPU game only without one
(`cpu_seat`: "no saved board"); the pause rule in the client mirrors it. Pause,
the abandon window and shutdown therefore park a CPU game like any other once
its first board is saved. `GameRegistry.resume` takes the snapshot route when
the file is there: the record is rotated aside as for a replay, the driver
gets `snapshot_from` instead of `replay_from`, `game.resumed` says
`from_snapshot`, and the seats are the recorded ones: each spec carries its
stream seat id, which the board recorded with its player (#24), and the
engine usernames are the recorded ones too (the id's first six
characters), which is what a board from before ids is matched by.
`POST /api/games/{id}/resume?opponent=llm` hands each CPU seat to an LLM pilot
at a snapshot resume: the spec keeps `was_cpu` (the username stays
`CPU<n>-…`), the label loses "(CPU)", the gameplan is prepared as for a new AI
seat, and `game.resumed` lists the seats under `cpu_to_llm` so the next resume
keeps the pilot. Only the game's creator may ask (it is their credit), and
their account is gated as for a new LLM game (`credits.md` "Who pays").
History offers "Resume vs AI pilot" beside Resume to the creator when a
provider is configured. A finished or left game deletes its snapshot.

**Verified (2026-09-20)** with `server/tests/e2e/resume.py --cpu` (free: no
LLM): a Free practice game on two Commander precons played to turn 3, the
server SIGKILLed, a new server: the game listed `paused · resumable` ("picks
up from the saved board"), `POST …/resume` answered `from_snapshot: true`,
"Resumed from the saved board — turn 3." reached the stream 0.3 s later, and
play continued to turn 5. The saved board was 295 KB (gzip) at turn 3; the
bears duel's in the harness 82 KB, written in 19 ms. The first attempt of
that run is what found the non-serializable card classes: the snapshot
failed silently in the engine log (no appender), which is why a failed write
now reaches the stream.

Not done: the thread-bound generator across a snapshot resume (the resumed
game draws from the shared generator, so a game's record is reproducible
from its seed only up to its first saved-board resume; see below).

### Every game (2026-10-01, [#25](https://github.com/narfman0/fullpod/issues/25))

The policy is on for **every** game, not only one with a CPU seat
(`XMageGame.snapshots` is `True`). `GameRegistry.resume` already took the
board whenever `snapshot.bin` was there, so a paused LLM game or table now
comes back in a second, exactly as it was, with nothing replayed — no
`_record_span`, no hold, no `replay_status.json`, no divergence. **Replay
is demoted, not deleted**: it is what the goldens, undo to any point and a
report's reproduction use, and what a resume falls back to when there is no
board — a game none of whose questions stayed open past the debounce (1.5 s)
was never written, and a refused board (`snapshot_error`) leaves none.
`diverged` is therefore a replay-route outcome only, and rare.

- **A record that starts at a board can't be replayed.** After a
  saved-board resume the session's engine record starts mid-game, and the
  resumed game draws from the shared generator, so replaying it from the
  seed would be another game. A game resumed from a board whose file is
  later gone is read-only (`board_lost`: "Was resumed from a saved board
  that is gone now…"); `history.summarize_game` counts those resumes
  (`snapshot_resumes`, from `game.resumed.from_snapshot`).
- **The park says which board it left.** `pause` — the Pause button, the
  abandon window and the shutdown/promotion park all go through it — asks
  the engine's `snapshot` status before the driver's cleanup sends
  `end_game`, and puts it on `game.parked` as `saved: {seq, turn, bytes,
  answers_since}`: the game seq of the question the last completed write
  was taken at, the turn that question was in, the file's size, and how
  many answers the record has after it — the ones a resume from that board
  asks again. The read is `final` (#50, pin 2026-10-02c): the engine starts
  no write after it and waits out one in progress, so what it names is the
  file that stays. Read without it, the game ran on until `end_game` and a
  write finishing in that gap replaced the board the park had just
  described (seq 181 at turn 10 said, turn 11 resumed). The turn is the
  engine's, taken when the file was written; before that it was read off
  the session's record, which is now the fallback. A
  session resumed from a board that has written none since gets the
  engine's "no write" and repeats what the park before said about the same
  file (without `answers_since`); no file, no `saved`. The park writes
  nothing itself: a board saved at a nested question would resume a
  half-done action, so the one it finds is the last top-level question's.
  The summary keeps the last park's `saved` until a resume, and History's
  button reads "Resume · turn 7" from it.
- **What a board resume can lose** is the answers given after the last
  completed write: at most the 20 s interval, or the 60 s staleness bound
  for someone who always answers mid-write (#26, above), and
  `answers_since` says how many. A replay resume lost none. That is the
  trade the issue accepted for an instant, exact board.
- **Health** splits `resumed` by mechanism (`resumed_snapshot`,
  `resumed_replay` on each day; the digest says "N resumed (a from the
  saved board, b replayed, c diverged)").
- **Parking is cheap now, so the solo window is short**: a solo game parks
  10 minutes after its last socket closes, not an hour after it was
  abandoned (owner decision 2026-10-01, `game-runtime.md` Lifecycle). The
  keepalive is unchanged (`deploy-fly.md` "Idle → $0").
- **Not built**: copying parked game dirs to object storage so any machine
  on the pin can resume them (#25's step 3) — a prod / second-machine
  concern, parked with B1–B6 (`roadmap.md`).

**Verified (2026-10-01)** with `server/tests/e2e/resume.py`, which now
leaves its last question open 25 s before the crash (past the 20 s
interval; the script answers everything at once, so without it no
question is held past the debounce and there is no board) and ends with
a SIGTERM so the shutdown park's `saved` is checked too; `--replay`
deletes the board after the crash to prove the fallback. All three E2E OK:

- `--cpu`: board 156 KB at the crash; `from_snapshot: true`, "Resumed
  from the saved board — turn 3." 0.3 s after the resume; played to turn
  5; the SIGTERM park said `saved: {seq 85, turn 6, 158 KB,
  answers_since 0}`.
- vs Haiku: board 162 KB; resumed from it at turn 5 (the question the
  script left open) in 0.2 s, nothing replayed; park `saved: {seq 100,
  turn 6, 164 KB, answers_since 0}`.
- vs Haiku `--replay`: the board deleted, the game still `resumable`
  ("picks up exactly where it stopped"), 53 decisions replayed in 0.8 s,
  played on to turn 5; the session after a replay resume keeps a board
  too (park `saved: {seq 108, turn 6, 150 KB}`).

`resume_survey.py --hold` at a two-human table never held before #50: the
seats' sockets close when the script stops playing, and past the survey's
5 s disconnect grace the table's "away" pass answered for them once a
second, under the 1.5 s debounce, so the park found a board from turns
earlier (a run on 2026-10-02: held at turn 4, parked at turn 9 with a
turn-4 board and 47 answers since). With `--hold` the grace is 60 s now.
After the fix, `2h0ai@4` and `2h1cpu@4 --hold` both parked at the held
question (`answers_since` 0) and resumed at the turn the park named.

## Across an engine pin (2026-10-01, [#21](https://github.com/narfman0/fullpod/issues/21))

A pin skew used to be a refusal: `resume_state` said `engine_changed`
whenever the record's pin was not the box's, because a replay under changed
card behaviour *might* diverge. But the replay already detects divergence —
every recorded answer matched by query type and id, every log line compared,
a mismatch parked read-only as `diverged` — so the refusal turned "might
diverge" into "certainly lost". Most pin moves are one fork commit, and a
game that never touched the changed card replays identically. Now a pin
skew is a try:

- **Across a pin, only replay.** A saved board is Java serialization against
  the pin that wrote it and may not even deserialize on another, so
  `GameRegistry.resume` (given the box's pin by the route) skips it and
  **deletes** it when the pins differ, and replays the record. Deleted, not
  kept: the replayed session writes its own board on the new pin, and an old
  one left behind would be loaded by the resume after it. The lobby's line
  says "the engine was updated since; resume replays the game and checks it
  holds."
- **The residue is `engine_changed`.** A game whose record can't be
  replayed from the seed has no route across a pin: one with an XMage-AI
  seat (its moves aren't recorded) and one whose session started from a
  board (its record starts mid-game, and the shared generator drew for it).
  With its board on disk it resumes on the same pin as before and is
  `engine_changed` on any other (`history.replayable`,
  `history.survives_pin_move`).
- **The pin compared is the last session's.** `summary.engine_pin` is the
  pin of `game.created`, then of each `game.resumed` (`engine.pin`): a game
  replayed onto pin B is a pin-B game, and its board and record are B's.
- **The record says what happened.** A resume across a pin puts
  `engine_pin_from` / `engine_pin_to` on `game.resumed`, so "the game went
  weird after the update" can be read against the pin move. The summary
  counts them (`pin_crossings`) and whether a replay that failed came after
  one (`crossed_diverged`); Health's day has `resumed_cross_pin` and
  `cross_pin_diverged`, and the digest adds "N across an engine update, M of
  them diverged" when there were any. A cross-pin replay that diverges is
  the existing `diverged` park; nothing new was built for it.
- **The deploy waits only for the residue.** `/api/status.games_pin_bound`
  counts the running games that couldn't cross (each session read once,
  not on every poll), `client.py status --wait-quiet S --pin-move` waits
  for that count, and `deploy-dev.yml` waits only when it is non-zero and
  the pin moves (`deploy-fly.md` §10).

Read-only reasons now, in reporting order: `unseeded`, `cpu_seat` (no
board), `board_lost` (resumed from a board that is gone), `diverged`,
`overlapped`, `engine_changed` (another pin, and no replayable record).

**Verified (2026-10-01)** with `resume_survey.py --hold --pin-move`, which
moves `engine/mage.pin` while each game is parked (one engine build, so a
pin move the games never touched) and puts it back after:

- `2h0ai@4`, a two-human table: board on disk at the park (T4, 157 KB),
  lobby "the engine was updated since…", `from_snapshot: false`, 124
  decisions replayed in 0.5 s with no divergence, played on to turn 13;
  `game.resumed` said `engine_pin_from: e81980ea…`, `engine_pin_to:
  survey-moved-e81980ea…`.
- `1h1cpu@4`, free practice with a board (T6, 191 KB): `engine_changed`,
  not offered.
- `1h1ai@4` vs Haiku: replayed 5 of 70 and parked `diverged` — at a
  replacement-effect order choice (Llanowar Reborn), whose recorded answer
  is a key of two per-run UUIDs the replay can never match, on any pin
  ([#49](https://github.com/narfman0/fullpod/issues/49)). Two same-pin
  replays of Haiku games without such a card (`--hold --replay`) replayed
  53/53 and 50/50. So the cross-pin route did what it is for — tried,
  caught the divergence, parked read-only with the seq — and #49 is the
  replay bug it surfaced, which every board-less resume shared. Fixed on
  `pin/2026-10-01d`: the record carries a keyed choice's index and text and
  the feeder answers by them (`docs/engine.md`, the `replacement-order`
  golden).

A real behaviour change between pins (a card the new commit changes) was
not staged: it is the same `diverged` park the line above shows.

Not in scope, as #21 said: a true drain — two machines, each game kept on
the one that owns it, the old one retired when its count hits zero — is
prod work (B1–B6, `roadmap.md`) and stays parked with the no-prod decision.
