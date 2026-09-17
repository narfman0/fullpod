# Re-architecture: the engine as a library — decision record

Prompted 2026-09-16 by the user ("moving away from mage-bench, probably
via a library the backend uses directly with XMage; a Rust backend is in
scope; even porting XMage is in scope though not high on the list").
Decided and done the same day: XMage hosted in-process in one JVM, in our
own fork, behind a loopback socket. **What exists now is described in
`engine.md`**; this file keeps the measurements and the reasoning that
led there.

## 1. What ran before (measured 2026-09-16)

One game in the browser was five JVMs and two Python processes:

| process | what | idle RSS | with one game |
|---|---|---|---|
| `mage.server.Main` | the XMage server: rules engine, tables, JBoss remoting | 998 MB | 1,103 MB |
| `ObserverMain` (warm) | a headless Swing client that creates the table and joins seats | 791 MB | 823 MB (consumed) + 762 MB (pool refill) |
| `BridgeClient` × 3 (warm) | per-seat client speaking MCP to Python | 104 + 101 + 101 MB | 153 + 103 + 101 + 101 MB |
| uvicorn + worker | the product server | 68 + 32 MB | 72 + 32 MB |
| **total** | | **2.2 GB** | **3.25 GB** |

So one game cost **+1.05 GB**, of which the engine's own game state is
**~105 MB** (the server JVM's delta); the rest is an observer JVM whose
only job is to click "create table" and "join". Fly measured the same
shape: idle ~2.1 GB, +1.2 GB per game, and Xvfb because the observer is a
`MageFrame` subclass (19 Swing/AWT files; `ObserverMain` skips the card
scan but not the frame).

Boot, local, warm disk, at the time:

- uvicorn answers in 4 s; engine + warm pool ready in **14 s**.
- Inside that, the server JVM takes **5.2 s** from `Starting MAGE SERVER`
  to `listening`: 1.4 s class-loading, **2.5 s "Loading cards"** (the
  32,122 card classes into the H2 card DB, 41 MB), 1.3 s user-stats DB.
- The remaining ~9 s is the observer's Swing client and three bridge JVMs
  booting in parallel and logging in.
- Fly: ~60 s cold wake (container 20 s + the above on a slower disk), then
  ~7 s from "Play" to the first decision (table create, three logins, seat
  join, mulligan).

Code carried then (lines, excluding card implementations):

| part | size | fate under option A |
|---|---|---|
| `Mage/` rules engine | 278,888 lines / 3,738 files | keep as is |
| `Mage.Sets/` cards | 32,122 classes (jar 62 MB) | keep as is — the moat |
| `Mage.Server/` | 14,157 | keep `PlayerFactory`, config, card loading; drop remoting, chat, tables, users |
| `Mage.Client.Bridge/` | 13,371 | ~1,000 (the query projection) survives as a `Player` |
| `Mage.Client.Observer/` | 4,665 | deleted |
| `magebench` Python | 27,985 (pilot 3,347) | deleted with its venv; the pilot loop rewritten in-house (`pilot.py`, `ai-opponents.md`) |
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

This is the whole reason that stack was five processes: XMage's only
`Player` implementations are a network human, three AIs, and a scripted
test player, so mage-bench had to be a *client* — an observer to create
the table, a bridge per seat to receive `GameClientMessage`s, and the
bridge's `BridgePublishedQueryBuilder` (~1,000 lines) to re-derive the
question from the message's option list. Every bug fixed in that seam
(the auto-tapper hiding mana sources, Yes/No labels, pile choices being
unanswerable, empty priority windows, the resume hold) was lost
information on that round trip. The typed calls above never lose it:
`chooseUse` *has* the labels; `playMana` *has* the unpaid cost; `choosePile`
*has* the two piles.

`Mage.Tests` already proves games run in one JVM with no remoting:
`TestPlayer` (4,727 lines) is a scripted `Player`, and the test base links
against `Mage.Server` only for `GameFactory`, `ConfigSettings` and card
loading — never a socket. Our headless host is the same shape as a test.

## 3. The options

**A — XMage in-process, our own player.** One JVM linking `Mage`,
`Mage.Sets` and the AI plugins, exposing a small local protocol. The
cheap variant reuses `HumanPlayer` unchanged and replaces `GameController`
with an in-process `PlayerQueryEvent` listener (a few hundred lines with
the live game, `Choice` and `Target` objects in hand — none of the
information loss of the client round trip); the fuller variant is our
own `PlayerImpl` subclass implementing the 18 methods. Expected: 5 JVMs →
1, ~1 GB → ~100–150 MB per game, no Xvfb, "Play" → first decision from
~7 s to under 1 s, and every seam-bug class above impossible rather than
fixed. Risks: the game thread blocks in our player (timeouts and concede
must go through `PlayerResponse`, never interrupt), and `HumanPlayer`'s
smart-stop logic is the spec to keep.

**B — a Rust backend.** The Python server was 100 MB and 4 s of the
picture; the JVMs were the other 2.1 GB and 10 s. A Rust host buys a
single static binary and a smaller product process but moves nothing
that matters until A has happened — and after A the JVM boundary is one
socket, which Rust speaks as easily as Python. The engine's own boot
(class loading + card DB) is reached by JVM-side means (AppCDS, CRaC),
not by Rust. Decision: not now; revisit once the seam is a socket and the
question is who should own the game loop.

**C — porting XMage.** 279 k lines of engine and 32,122 hand-written card
classes; a port is either a transpiler verified against goldens or a new
rules engine. Not a route to anything on the list within a year; in
scope, not planned.

## 4. What was chosen, and what it bought

Option A, cheap variant. Spike (a JUnit test: `HumanPlayer` answered by
an in-process listener vs `ComputerPlayer7` to turn 3) said yes on every
question in 8 ms to the first decision; then the fork, the module, the
product switch behind a flag, the flip — all on 2026-09-16, deployed to
dev on 2026-09-17.

| | before (five JVMs) | now (one JVM) |
|---|---|---|
| processes per game | 5 JVMs + Xvfb | 1, shared |
| app start → engine ready | 14 s (dev box); ~60 s cold wake on Fly | 5 s; 20 s on Fly |
| idle RSS | 2.2 GB | 0.9 GB |
| per game | +1.05 GB | tens of MB (+ heap headroom the CPU player's simulations take) |
| "Play" → first decision | ~7 s | 0.1–0.4 s (1.1 s on Fly) |
| image | 2.0 GB | 999 MB |
| code at the seam | 13.4 k (bridge) + 4.7 k (observer) Java, 28 k Python runtime, 2.4 k ours | 1.9 k Java (`Mage.Player.Seat`), ~1 k Python (`seat_engine.py`, the merged driver, `pilot.py`) |

## 5. Where the code lives

`narfman0/mage`, a plain public fork of `magefree/mage` (not a second
fork of mage-bench — mage-bench vendors XMage as a tree snapshot, and the
half of its engine delta the in-process route needs is five commits,
+3.3 k lines; the server/remoting half was dropped). Branch `fullpod` =
the upstream release tag + those commits + our module; refresh is a
rebase onto the next tag; every pin is a tag. `engine-fork.md` has the
branch, `engine-refresh.md` the recipe.

## 6. Things learned on the way

- The mage-bench engine delta was not the "5 patches, 796 lines" its git
  history suggested: the vendored refresh had carried the earlier
  changes forward invisibly. The true delta was 86 files, +7.3 k.
- The remote image build needs javac forked out of the Maven JVM;
  compiling `Mage.Sets` in-process ran the builder's heap out.
- XMage keys a double-faced card's front face as a playable object
  beside the main card; the views know only the main card. The old
  bridge showed it as "Unknown (…) (activate)"; the renderer skips faces.
- The engine keeps a command-zone object only while the commander card
  is physically there; a board that wants a command zone must ask the
  player for its commander ids.
