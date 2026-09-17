# Re-architecture: the engine as a library

Investigation, 2026-09-16 (prompted by the user: "moving away from mage
bench, probably via a library the backend uses directly with xmage; a Rust
backend is in scope; even porting xmage is in scope though not high on the
list"). Measurements are from this machine (local `make server`, JDK 25)
and the Fly dev box (`deploy-fly.md` §1). The recommendation is at the end;
nothing here is started.

## 1. What runs today, measured

One game in the browser is five JVMs and two Python processes:

| process | what | idle RSS | with one game |
|---|---|---|---|
| `mage.server.Main` | the XMage server: rules engine, tables, JBoss remoting | 998 MB | 1,103 MB |
| `ObserverMain` (warm) | a headless Swing client that creates the table and joins seats | 791 MB | 823 MB (consumed) + 762 MB (pool refill) |
| `BridgeClient` × 3 (warm) | per-seat client speaking MCP to Python | 104 + 101 + 101 MB | 153 + 103 + 101 + 101 MB |
| uvicorn + worker | the product server | 68 + 32 MB | 72 + 32 MB |
| **total** | | **2.2 GB** | **3.25 GB** |

So one game costs **+1.05 GB**, of which the engine's own game state is
**~105 MB** (the server JVM's delta); the rest is an observer JVM whose
only job is to click "create table" and "join". Fly measures the same
shape: idle ~2.1 GB, +1.2 GB per game, and Xvfb because the observer is a
`MageFrame` subclass (19 Swing/AWT files; `ObserverMain` skips the card
scan but not the frame).

Boot, local, warm disk:

- uvicorn answers in 4 s; engine + warm pool ready in **14 s**.
- Inside that, the server JVM takes **5.2 s** from `Starting MAGE SERVER`
  to `listening`: 1.4 s class-loading, **2.5 s "Loading cards"** (the
  32,122 card classes into the H2 card DB, 41 MB), 1.3 s user-stats DB.
- The remaining ~9 s is the observer's Swing client and three bridge JVMs
  booting in parallel and logging in.
- Fly: ~60 s cold wake (container 20 s + the above on a slower disk), then
  ~7 s from "Play" to the first decision (table create, three logins, seat
  join, mulligan).

Code we carry (lines, excluding card implementations):

| part | size | fate under option A |
|---|---|---|
| `Mage/` rules engine | 278,888 lines / 3,738 files | keep as is |
| `Mage.Sets/` cards | 32,122 classes (jar 62 MB) | keep as is — the moat |
| `Mage.Server/` | 14,157 | keep `PlayerFactory`, config, card loading; drop remoting, chat, tables, users |
| `Mage.Client.Bridge/` | 13,371 | ~1,000 (the query projection) survives as a `Player` |
| `Mage.Client.Observer/` | 4,665 | deleted |
| `magebench` Python | 27,985 (pilot 3,347) | pilot loop kept as a dev tool; runtime path deleted |
| our seam: `xmage_game.py` 1,289 + `xmage_launch.py` 695 + `bridge_protocol.py` 405 | 2,389 | rewritten once, against a typed interface |

## 2. The engine's actual API surface

The engine talks to a seat through one interface, `mage.players.Player`
(291 methods; `PlayerImpl` 5,795 lines implements the mechanics). The
decision surface a host has to answer is 18 methods:

`chooseMulligan`, `chooseUse` (yes/no with the engine's button labels),
`choose` (a `Choice`: modes, colours, names), `chooseTarget`,
`chooseTargetAmount`, `choosePile`, `chooseMode`, `chooseAbilityForCast`,
`chooseLandOrSpellAbility`, `chooseTriggeredAbility`,
`chooseReplacementEffect`, `chooseRingBearer`, `playMana`, `announceX`,
`getAmount`, `getMultiAmount`, `selectAttackers`, `selectBlockers` — plus
`priority`, which is where "pass or act" lives.

Every one of these is a synchronous call on the game thread that returns
the answer. `HumanPlayer` (3,040 lines) is what turns that into a network
protocol: 26 `game.fire*Event` calls publish a `PlayerQueryEvent`, then
`waitForResponse` parks the game thread on a `PlayerResponse` monitor
until a client thread `notifyAll`s with the click. `GameController` in
`Mage.Server` listens to those events and knows 15 kinds (`ASK`, `SELECT`,
`PICK_TARGET`, `PLAY_MANA`, `PLAY_X_MANA`, `AMOUNT`, `MULTI_AMOUNT`,
`CHOOSE_ABILITY`, `CHOOSE_CHOICE`, `CHOOSE_MODE`, `CHOOSE_PILE`,
`PICK_ABILITY`, …). `HumanPlayer` has no `mage.server` import; the
coupling is all through the event and the response object.

This is the whole reason the current stack is five processes: XMage's only
`Player` implementations are a network human, three AIs, and a scripted
test player, so mage-bench had to be a *client* — an observer to create
the table, a bridge per seat to receive `GameClientMessage`s, and the
bridge's `BridgePublishedQueryBuilder` (~1,000 lines) to re-derive the
question from the message's option list. Every bug we've fixed in the seam
(the auto-tapper hiding mana sources, Yes/No labels, pile choices being
unanswerable, empty priority windows, the resume hold) was lost
information on that round trip. The typed calls above never lose it:
`chooseUse` *has* the labels; `playMana` *has* the unpaid cost; `choosePile`
*has* the two piles.

`Mage.Tests` already proves games run in one JVM with no remoting:
`TestPlayer` (4,727 lines) is a scripted `Player`, and the test base links
against `Mage.Server` only for `GameFactory`, `ConfigSettings` and card
loading — never a socket. Our headless host is the same shape as a test.

## 3. Option A — XMage in-process, our own `Player`

One JVM (`fullpod-engine`) that links `Mage`, `Mage.Sets`, the AI player
plugins and the slice of `Mage.Server` the tests use, and exposes a small
local protocol to the product server. Inside it:

- `SeatPlayer extends PlayerImpl` — implements the 18 methods by
  rendering the question with the projection code lifted from
  `BridgePublishedQueryBuilder` into exactly the JSON `bridge_protocol.py`
  understands today (`response_type`, options, `yes_text`/`no_text`,
  amount bounds, piles), posting it to the host, and blocking on a future
  for the answer. The same class serves the human seat and the pilot seat;
  the host decides who answers. `ComputerPlayer7` stays as the free CPU
  opponent, unchanged.
- Board views come from `game.getState()` via the existing `GameView`
  (585 lines) / `CardView` (1,640) — the same objects the bridge already
  serialises, minus a network hop. The engine's log lines come from the
  `TableEvent` listener (`addTableEventListener`) instead of `recent_chat`.
- Game creation is `GameFactory.createMatch` + `PlayerFactory.createPlayer`
  + `game.addPlayer` + `game.loadCards` + `game.start` — the sequence
  `CardTestPlayerAPIImpl` runs before every test. No table, no room, no
  chat, no user. Seeds, decklists, mulligan type are constructor arguments.
- Undo/resume: `game.rollbackTurns` is a `Game` method; the replay feeder
  we built for resume (`save-resume.md`) becomes "a `SeatPlayer` whose
  answers come from a list", which is also the golden harness (§5).

Protocol between JVM and product server: a local socket with newline JSON,
the three messages we already have — `decision` (out), `answer` (in),
`state`/`event` (out) — plus `create_game`/`end_game`. That is
`xmage_launch.py`'s stdin command channel generalised. gRPC or JNI later
if the JSON hop ever shows up in a profile; it won't at one decision per
few seconds.

What it buys, against the table in §1:

- Processes per game: 5 JVMs → 1, shared. Per-game memory: ~1.05 GB →
  ~100–150 MB (the engine state only). Idle: 2.2 GB → ~1.1 GB (one JVM;
  no pool needed since seating is a method call).
- Boot: 14 s → ~6 s locally (the server JVM's 5.2 s, dominated by card
  loading — the AppCDS/JVM checkpoint route in §4 attacks that). Fly cold
  wake ~60 s → ~30 s; "Play" to first decision ~7 s → well under 1 s
  (no logins, no table, no seat race).
- Xvfb gone. `mage-bench.pin` becomes a pin of our own engine module; the
  fork shrinks to XMage + `Mage.Player.Seat`.
- Every seam bug class in §2 becomes impossible, not fixed.

What it costs: rewriting our 2.4 k-line seam (once — it was just split into
steps for this), porting ~1,000 lines of projection Java into a `Player`,
and losing mage-bench's pilot harness *as the runtime* (it stays as a dev
tool that can still drive the old client path, or is re-pointed at the new
socket — the pilot only needs `get_action_choices`/`choose_action`, which
the socket provides verbatim).

Risks, in order: (1) `PlayerImpl` has a lot of state the engine mutates
directly; `HumanPlayer`'s 3,040 lines are mostly *not* protocol — they're
the "smart stop"/auto-pass logic (`passPriorityUntilNextYourTurn`, the
holding-priority rules, the auto-pay-mana that we already fought). Read
it as the spec for what `SeatPlayer` must reproduce, and expect half of
it to come along. (2) Threading: the game thread blocks in our `Player`,
exactly as it does in `HumanPlayer`; timeouts and concede must be done the
way `PlayerResponse` does them (the 30 s `RESPONSE_WAITING_TIME_SECS` loop),
not by interrupting the game thread. (3) Card loading wants the H2 DB and
`Mage.Server`'s config XML; the tests show what the minimum is.

## 4. Option B — a Rust backend

The product server is I/O glue: processes, streams, websockets, a document
store, an HTTP API, a card index. Measured, it is **100 MB and 4 s** of the
picture; the JVMs are the other 2.1 GB and 10 s. A Rust rewrite of the
Python (~14 k lines across `server/` today) buys a single static binary
and a faster, smaller *product* process, but does nothing about the number
that matters until option A has happened — and after A, the JVM boundary
is one socket, which Rust speaks as easily as Python.

Where Rust would actually move the numbers, after A:

- **Startup**: the 5.2 s engine boot is class loading + card DB, not
  Python. JVM-side fixes reach it directly: AppCDS archives (~2× on class
  loading, free), CRaC checkpoint/restore (sub-second restore of a warm
  engine, needs a CRaC JDK on the box), GraalVM native-image of the
  engine (32 k card classes through native-image is a real project, and
  reflection over card classes — `CardRepository` scans them — needs
  config; unproven). None of these need Rust.
- **Binary size**: today's runtime is 2.2 GB of build tree, of which
  `Mage.Sets` (62 MB jar) + `Mage` (7 MB) + deps (~200 MB of `~/.m2`) are
  what actually runs. A single fat jar + a Rust binary is ~300 MB; the
  Python venv + uvicorn is ~100 MB of that today. Modest.
- **Memory**: the product process is 100 MB of the 3.25 GB. Rust makes it
  ~10 MB.

So: Rust is the right language for the *host* if the product server is
being rewritten anyway, and a fine home for the socket client, the event
store and the websocket fan-out. It is not a route to smaller/faster on
its own, and it costs the Python surface we test against (210 tests, the
`client.py` smoke/pod harness, Playwright checks, the Anthropic pilot
adapter). Recommendation: **not now**; revisit after A when the seam is a
socket protocol and the question is "who should own the game loop".

## 5. Option C — porting XMage

The rules engine is 279 k lines; the cards are 32,122 classes written by
hand over fifteen years against that engine's ability/effect/watcher
model. A port is either (a) a transpiler from the card Java to the target
(the card classes are stylised enough — `Ability`/`Effect`/`Cost`/`Target`
composition — that a mechanical translation of most of them is plausible,
but "most" is not "all", and the ~10 % that need hand work are the
complex ones), verified against goldens we'd have to generate from the
Java engine first; or (b) a different, data-driven card model, i.e. a new
rules engine — which is the thing that has never been finished by anyone
outside WotC and the XMage/Forge projects.

Not a route to anything on this list (startup, size, memory, seam bugs)
within a year. The only thing that would make it current is XMage's design
blocking A, and §2–3 say it doesn't. Recorded as in scope, not planned.

## 6. The golden harness without mage-bench

mage-bench's value that isn't the runtime: scripted pilots
(`golden_*` scenarios), the blunder audit, the decision fixtures the
server's tests replay, and the `TestPlayer`-like ability to say "at this
decision, pick that". Under A all of these are a `SeatPlayer` whose
`answer` comes from a script, run in the same JVM as JUnit — i.e. what
`Mage.Tests` is, with our projection JSON as the assertable surface
instead of the engine's internals. The server-side fixtures
(`tests/fixtures/*.jsonl`) stay byte-compatible because the projection is
the same code; the regen recipe becomes `mvn test -pl Mage.Player.Seat`
rather than a sequential make target that needs the whole pool up.

## 7. Where the code lives: `narfman0/mage`, a fork of upstream XMage

Decided 2026-09-16 (user): a plain public fork of `magefree/mage`, not a
second fork of mage-bench, and managed as branches on top of upstream's
release tags. Done the same day: **github.com/narfman0/mage**, branch
`fullpod`, tag `pin/2026-09-16`, checked out at `engine/mage`
(gitignored).

**What mage-bench actually carries on the engine side.** mage-bench
vendors XMage 1.4.61V1 as a tree snapshot, and its *git history* since
that refresh shows only our 5 later commits (796 lines) — but the refresh
itself carried mage-bench's own engine changes forward, invisibly. The
real delta against the upstream `xmage_1.4.61V1` tag is **86 files,
+7,289 / −373 lines**, none of it in `Mage.Sets`. Sorted:

| carried onto `fullpod` (45 files, +3,285 / −98, 5 themed commits) | dropped (the rest) |
|---|---|
| Build: Java 21 release, H2 2.4 (the DB format the card DB files use) | mage-bench's other root-pom edits (cache, timestamps, plugin bumps) |
| Engine: seed on `GameOptions`/`MatchOptions`, `LinkedHashMap` where `HashMap` leaked order, `ShortIdRegistry`, `ServerGameEventLogCollector` (the event stream fullpod reads), `ReplayFeederCollector`/`ReplayScript` (resume) | `Mage.Server` entirely (928 lines: tables, watch, seeding through the remoting) |
| Views: `controllerId`/`shortId` on cards, `BLOCKABLE_ATTACKERS`, `GameView` extras | `Mage.Common` remoting (`WatchResult`, `SessionImpl`, `MageServer`, jboss shims) |
| `HumanPlayer`: the response window that survives a slow client | `Mage.Tests`/`Mage.Verify`/log4j/jumpstart data tweaks |
| Card DB: H2 open-with-retry, no lazy loads during the scan, microsecond log layout | |

The dropped half is exactly the client/server protocol the in-process
route makes unnecessary. x is therefore 5 engine commits of ~3.3 k lines
today, larger than the doc first claimed and honest; the goal is still to
shrink it by upstreaming the generic ones (seed-on-game, blocker hints,
the H2 bump).

**Build.** Against an isolated local repo so it never clobbers the
mage-bench build the product still runs on (same `org.mage:*:1.4.61`
coordinates): `~/.m2-fullpod-engine`, seeded from `~/.m2` plus the
unchanged `mage-sets` / AI / game-type jars, which are byte-identical
between the two trees. `mvn -Dmaven.repo.local=~/.m2-fullpod-engine/repository
install -DskipTests -pl Mage,Mage.Common,Mage.Server.Plugins/Mage.Player.Human`
(plus the two parent poms with `-N`) takes **34 s**; the spike passes
against it unchanged (10 ms to first decision, 331 ms to turn 3).

**How the branches are managed:**

- `fullpod` = upstream release tag + the engine commits + our module
  directory (which upstream doesn't have, so it never conflicts) + the
  harness. Only the engine commits can conflict on a rebase.
- **Pin release tags, not `master`.** Upstream tags every release
  (`xmage_1.4.60V3`, `xmage_1.4.61V1` is current); the tag is what the
  public server runs. `master` gets daily card churn.
- **Refresh = rebase.** `git rebase --onto xmage_1.4.62V1 xmage_1.4.61V1
  fullpod`, fix conflicts, rebuild, goldens, force-push.
- **Tag every pin** (`pin/<date>`) before rebasing: a rebase orphans the
  old `fullpod` commits, so a pin file pointing at a bare SHA could be
  GC'd. The CI check becomes "the pin is a tag on the fork".
- **Clone size**: `git clone --filter=blob:none` at the tag is **200 MB
  and 5 s** (mage-bench's checkout is a 2.2 GiB pack).
- **No product code in it** — only what the engine needs to be
  embeddable. The socket protocol and the pilot live in `fullpod`; the
  pilot loop (`magebench.pilot`) moves into `fullpod_server`.

## 8. Spike result (step 1, done 2026-09-16)

First on branch `spike/seat` of the mage-bench fork, then re-run
unchanged on `narfman0/mage:fullpod` (§7); module `Mage.Player.Seat`,
one JUnit test (`SeatSpikeTest`): a `TwoPlayerDuel` in one JVM, a
`HumanPlayer` seat whose `PlayerQueryEvent`s are answered by an
in-process listener (GameController's role, minus the network) against
`ComputerPlayer7`, to turn 3. Run from the module dir with
`mvn -o test` against the installed jars; no root-reactor change.

What it needed beyond the test base's recipe: `game.setGameOptions(new
GameOptions())`, and a `Match` with both players added
(`ComputerPlayer7`'s simulation copies `MatchPlayer`; the server gets it
from the table). No `mage.server` class is loaded at all.

Measured (warm disk, JDK 25):

| | |
|---|---|
| card scan (32,122 classes into the copied H2 DB) | 3.5 s warm, 12.9 s first run in a fresh JVM |
| game start → first decision to the seat | **8–12 ms** |
| three turns, 10 decisions, CPU seat thinking | **286 ms** |
| JVM at game end | heap 263 MB, **RSS 855 MB** |
| whole `mvn test` including compile | 6.6 s |

What the listener saw, from the event's own objects: `PICK_TARGET`
"Select a starting player" (2 targets, required); `ASK` "Mulligan down
to 6 cards?" with `UI.left.btn.text` / `UI.right.btn.text` in the
options — the labels we had to add to the bridge as `yes_text`/`no_text`
are simply there; `SELECT` at each priority window with a `GameView`
rendered from `game.getState()` at that instant (hand 7, battlefield 0,
life 20 …). `game.end()` from the answer thread ended the game cleanly
while the game thread was parked in `waitForResponse`.

So the spike says yes on every question it was asked: the engine runs
without the server's remoting; the `HumanPlayer`-reuse variant works
(its smart-stop logic ran — "skips Draw step", "skip attack" — with no
code of ours); the game thread blocks and resumes on `setResponse*`;
views render in-process. The 855 MB is one JVM holding the whole card
corpus, against 2.2 GB idle today; per game it is the ~100 MB the
server JVM's delta already showed.

## 9. The module (step 2, done 2026-09-16)

`Mage.Player.Seat` on `narfman0/mage:fullpod` (`c5ddccd`, tag
`pin/2026-09-16b`), 1,900 lines of Java, in the reactor, with CI
(`.github/workflows/seat.yml`: build the engine modules, run the harness).

| class | role |
|---|---|
| `SeatPlayer extends HumanPlayer` | the seat. Everything HumanPlayer does is inherited; `playManaHandling` is overridden to tap the obvious source itself (a plain tap-for-mana ability covering a coloured pip still owed, else generic; fixed colours before any-colour; never anything with a real cost — that stays the person's call), asking only when nothing obvious pays, cancelling with a message when nothing can. Floating mana is spent first, so "tap your own, then cast" keeps working. |
| `DecisionRenderer` | `PlayerQueryEvent` + live `GameView` → the decision JSON the product reads today (`action_type`, `response_type`, `choices` with `index`/`id`/`name`, `combat_phase`, `already_attacking`, `incoming_attackers`, `can_block`, `yes_text`/`no_text`, piles, amounts, board/stack/combat/context). All 15 query kinds. Ported from the bridge's projection; the input is engine objects, not a client message re-parsed. |
| `Views` | board, stack, combat and target rendering from views; short ids come from the game's own `ShortIdRegistry`, so a view's id and a lookup can never disagree. |
| `GameHost` | one game in this JVM: created as the engine's tests do it, a `PlayerQueryEvent` listener (GameController's job minus the network), answers via `setResponse*` from a non-game thread, batch attackers/blockers answered across the engine's re-asks, decisions recorded to `server_game_events.jsonl` through the data collectors exactly as before. API: `awaitDecision(seat, timeout)`, `chooseAction(seat, args)`, `state`, `rollback`, `concede`, `end`. |
| `SeatHost` | the service: newline-JSON over a loopback socket, one JVM for many games, requests handled concurrently so one seat's blocking `next_decision` never holds another. `create_game`, `next_decision`, `choose_action` (same arguments as the bridge's tool: `choice` index / short id / yes / no, `attackers`, `blockers`, `amount`, `amounts`, `pile`, `text`), `state`, `rollback`, `concede`, `set` (`offer_mana_sources`, `auto_pay`), `end_game`, `ping`. Prints `SEATHOST_PORT=<n>` when ready. |

Harness (`GameHostTest`, `SeatHostTest`): a scripted seat against
`ComputerPlayer7` through the host API — plays lands, casts Grizzly Bears
with **no mana prompt reaching the seat**, declares an all-attack that the
batch confirms across the engine's re-ask, asserts every decision's
shape and that the record is on disk — and the same over the socket.
**34 decisions in 0.7 s** including the CPU's thinking, 35 ms to the first.

What the answer side maps to, for the record: `yes`/`no` → boolean
(cancel of an ability picker is a null UUID, of a choice a null string);
index → the backing engine object (UUID, `ManaType`, choice key,
`special`); `attackers=all` → the engine's special button then a confirm;
`attackers=p1,p2` → one UUID per re-ask then confirm; `blockers=p5:p1` →
blocker UUID, the attacker on the engine's target question (or skipped
when it auto-assigned), confirm; `amount` → integer; `amounts` →
space-joined string (`MultiAmountType.parseAnswer`); `pile` → boolean.

Not yet exercised by the harness: piles, amounts, modes, X, blocks
against a CPU attack (the CPU in the harness never attacks). Those come
with the goldens when the product path is switched (step 3) and real
decks run through it.

## 10. The product on the seat engine (step 3, done 2026-09-16)

`FULLPOD_ENGINE=seat` (`docs/configuration.md`): the app starts one
`SeatHost` JVM (`seat_engine.py`: classpath from the fork's own Maven
repo, card DB seeded from the checkout, waits for `SEATHOST_PORT=`)
instead of the XMage server + observer + bridge pool, and the registry
hands games to `SeatGame` — `XMageGame` with the seam swapped:
`create_game` instead of observer + bridges, `next_decision` /
`choose_action` instead of `pass_priority` / `choose_action` over MCP.
The decision JSON is the bridge's, so `bridge_protocol.py`, the event
stream and the client are untouched; the engine record
(`server_game_events.jsonl`) is written by the same collector into the
same game dir. CPU opponents only until the pilot loop moves in; resume
not yet (the replay feeder is in the fork; wiring `replayFrom` is small).

Measured locally (JDK 25, warm disk), `make smoke` and three consecutive
CPU games to turn 6 against one server:

| | bridge engine (§1) | seat engine |
|---|---|---|
| processes | 5 JVMs + Xvfb | **1 JVM** |
| app start → engine ready | 14 s | **5 s** |
| idle RSS | 2.2 GB | **0.9 GB** (894 MB JVM + 62 MB uvicorn) |
| "Play" → first decision | ~7 s | **0.1–0.4 s** |
| game created | 0.1 s | 0.0 s |
| turn 6, CPU opponent | — | 0.6–4.1 s |
| RSS after 3 games | +1.05 GB per game | +41 MB, +6 MB, then +578 MB |

The last row is honest: the JVM's heap grows into its `-Xmx` (2 GB here)
under the CPU player's simulations and RSS doesn't come back down after
GC. That is headroom, not a per-game cost — the third game's turn 6
took 4 s of AI thinking and the heap expanded once — but it means the
Fly number to plan for is the heap ceiling, not the idle figure:
`FULLPOD_JVM_HEAP_SEAT=1536m` on the 4 GB box leaves room for the app
and the card index, against 4 GB of ceilings for the old pool alone.

Not exercised yet on this path: a browser session (Playwright), a
two-human pod, undo, concede from the UI, and every decision kind the
harness can't reach (§9). The bridge engine stays the default; nothing
about the deployed box changed.

## 11. The flip (step 4, done 2026-09-16)

The seat engine is the engine. `xmage_launch.py` (XMage server, warm pool,
observer and bridge JVMs, Xvfb) is deleted; `xmage_game.py` is the merged
driver; `FULLPOD_ENGINE` is gone; the image builds the fork at
`engine/mage.pin` with `mvn -pl Mage.Player.Seat -am`, one classpath, no X
libs; `deploy.sh` and the CI pin check read the new pin; the precons the
product bundles moved into `server/data/precons` (from mage-bench, MIT);
the implemented-card list derives from the fork's `Mage.Sets` sources
(32,283 names, identical). mage-bench is no longer read by anything.

## 12. What else moved in

- **The LLM pilot** (`pilot.py`): an AI seat is a `SeatPlayer` answered by
  the model, which only picks among `options_for(result)`. Routine windows
  need no call (empty, Arena-style passes, mulligans by land count, the
  starting player, trigger order, a failed auto-pay); an illegal answer is
  reprompted once with the legal list, then the safe default; errors and a
  reached budget put the seat on autopilot, loudly; the gameplan is the
  cached system prefix; usage goes to the ledger; reasons stream as
  `ai.thought`. mage-bench's 3.3 k-line pilot and its venv are not shipped.
- **Resume**: `create_game {replay_from, hold_through_seq}`; the engine's
  feeder answers the record, no seat sees a held question. Proven: paused at
  turn 3, resumed with 29 decisions replayed, played on with no errors.
- **Undo**: `rollback` → `game.rollbackTurns` in-process (harness: from turn
  3 back to 2). Two-human pods: 0.7 s to turn 3.

In the container (`make image`, 999 MB, was 2.0 GB): engine ready 5 s after
`run` (was 20 s), a CPU game to turn 6 in 1.2 s, RSS 0.93 → 0.98 GB across
a game. **On Fly (dev, 2026-09-17, shared-cpu-4x, 8 GB, `FULLPOD_JVM_HEAP_SEAT=3072m`):**
first HTTP 200 **4 s** after a cold wake, engine ready **20 s** (was ~60 s);
the post-deploy smoke got its first decision 1.1 s after Start and turn 3
in 2.5 s; the two-human pod reached turn 3 in 1.8 s. The remote image
build needs javac forked out of Maven (`-Dmaven.compiler.fork=true`) —
the in-process compile of `Mage.Sets` ran the builder's heap out.
Numbers held against §10's targets: idle 0.9 GB (target ≤ 1.2), per game
≈ +50 MB with the JVM's heap headroom on top (target ≤ 200), "Play" →
first decision 0.1–0.4 s (target < 1 s); Fly cold wake 20 s (target ≤ 30 s).

## 13. Recommendation and phased path

Do **A**, in a way that keeps `main` playable at every step. Do not do B
yet; C never on current evidence.

1. **Spike** — done, §8. The `HumanPlayer`-reuse variant holds, so the
   module is a listener plus answer plumbing, not a `Player`.
2. **The fork (§7) and the module (§9) — done.** `xmage_launch.py` still
   has to learn to launch `SeatHost` beside the existing pool.
3. **Server switch behind a flag — done, §10.** Still to run on it:
   `client.py pod`, the Playwright checks, undo/concede from the UI;
   goldens diff the decision stream between paths.
4. **Flip the default, delete the pool — done, §11–12.**
5. **Then measure again**, and only then decide about AppCDS/CRaC for
   the 5 s boot, and about a Rust host.

Numbers to hold ourselves to after step 4: idle ≤ 1.2 GB, per game
≤ 200 MB, Fly cold wake ≤ 30 s, "Play" to first decision < 1 s.
