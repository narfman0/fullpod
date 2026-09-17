# Engine: our XMage fork — design (as built, 2026-09-16)

`engine/mage` is a gitignored checkout of **github.com/narfman0/mage**, a
plain public fork of `magefree/mage`, branch `fullpod`, pinned by
`engine/mage.pin`. It replaced the mage-bench fork (five JVMs per game:
XMage server, a Swing observer, a bridge JVM per seat, Xvfb) with one JVM
hosting games in-process — the investigation, measurements and the
phased path are `rearch.md`. Conventions (also in `CLAUDE.md`): every
change is a commit on `fullpod`, pushed to the fork, the pin bumped and
tagged; no product code lives in the fork.

## What the branch is

```
xmage_1.4.61V1                       upstream release tag, untouched
 + Build: Java 21 release and H2 2.4
 + Engine: seeded games, stable ids, game-event and replay-feeder collectors
 + Views: controller and short id on cards, blockable attackers, game view extras
 + HumanPlayer: response window that survives a slow client
 + Card DB and logging: H2 open-with-retry, no lazy loads during the scan
 + Mage.Player.Seat                  our module (upstream has no such path)
 + .github/workflows/seat.yml        CI: build the engine modules, run the harness
```

The five engine commits are the half of mage-bench's engine delta the
in-process route needs (+3.3 k lines; the server/remoting half was
dropped). x = 5 is the number to keep small: seed-on-game, the blocker
hints and the H2 bump are upstreamable.

## Mage.Player.Seat

Our module: the engine as a local service. What it is and how the pieces
fit — `SeatHost`, `GameHost`, `SeatPlayer`, `DecisionRenderer`, `Views`,
the record, the harness — is `engine.md`.

## What could go upstream (investigated 2026-09-17)

Upstream (`magefree/mage`, 313 commits on `master` since our tag) merges
card implementations daily and engine changes from outsiders rarely; it
targets **Java 8** for the engine and client (our production hunks are
Java 8 clean; only our tests use newer syntax). Each of our commits,
sorted against upstream `master` as of today (none of the files below
changed upstream except `GameImpl`, `PlayerImpl`, `GameState`,
`HumanPlayer` and `CardView`, lightly):

| change | verdict | why |
|---|---|---|
| **Blockable attackers per blocker** on the declare-blockers select (`BLOCKABLE_ATTACKERS`, 27 lines in `Constants` + `HumanPlayer.selectBlockers`) | **PR-ready** — branch `upstream/blockable-attackers` on our fork, rebased on `master`, builds against Java 8 | generic: any client or bot benefits; same `canBlock()` the engine validates with; GUI unchanged |
| **Response window opened before the callback fires; a pre-arrived answer is kept** (`HumanPlayer.prepareForResponse` / `waitForResponse`, `PlayerResponse.hasSyncResponse`) | **worth a PR, with care** — a real race (an answer landing before `waitForResponse` was stranded until the next prompt); needs the test rewritten to Java 8 and `Mage.Player.Human`'s pom given a test dir, or the test dropped | correctness for every client; upstream saw it only as rare "frozen dialog" reports |
| **`LinkedHashMap`/`LinkedHashSet` where `HashMap` order leaked into play** (`Exile`, `GameState.lookedAt`, `LookedAt`, `Revealed`, `PlayerImpl` key choices, `Deck` card set) | **PR-ready, small** — 6 one-line swaps | deterministic iteration under a seed; also makes revealed/looked-at lists render in a stable order |
| **H2 open-with-retry, no lazy loads during the card scan** (`DatabaseUtils.openH2ConnectionWithRetry`, `CardScanner.scanning`) | **PR-able but reshaped** — upstream is on H2 1.4.197; our retry was for several JVMs sharing one DB file, which upstream's topology doesn't do; the no-lazy-load-during-scan part stands alone | robustness; ask first whether they want the retry |
| **Per-game seed** (`GameOptions.gameSeed`, `MatchOptions`, `GameImpl.resolveGameSeed`, seats sorted by name when seeded) | **reshape first** — upstream has only the JVM-wide `-Dxmage.game.seed`; a per-game seed is a small improvement for their tests, but ours also carries the name-order seating rule | plausible, needs a conversation on their Discord |
| `controllerId` / `shortId` on `CardView`, `GameView` extras (`gameSeq`, short-id assignment) | `controllerId` alone is generic (stack items know their controller); the rest is our naming | split `controllerId` off if ever bundled with another PR |
| `ShortIdRegistry`, `ServerGameEventLogCollector`, `ReplayFeederCollector`/`ReplayScript`, `BridgeLogEntry`, `gameSeq` | **fork-only** | our record format and resume model |
| Java 21 release / H2 2.4 build | **fork-only** | upstream stays on 8 for the client |
| `MicrosecondPatternLayout` | fork-only | logging taste |
| `Mage.Player.Seat` | **fork-only for now** — a "headless game host" module might interest them as a test/bot harness; ask before writing a PR | our product's seam |
| The DFC-face-as-playable fix | not an engine change — it lives in our renderer; upstream's own GUI relies on the face being marked playable | — |

Order to open: blockable attackers (ready) → the `LinkedHashMap` swaps →
the response window with a Java 8 test → then ask about the seed. Every
merged one is one fewer commit to rebase (`engine-refresh.md`).

## Building

`make engine` (= `engine/setup-engine.sh`): clone at the pin
(`--filter=blob:none`, 200 MB), `mvn install -pl Mage.Player.Seat -am`
into the engine's own Maven repo (`~/.m2-fullpod-engine`, `FULLPOD_SEAT_M2`)
so another XMage build on the box with the same `org.mage:*:1.4.61`
coordinates is never clobbered, the runtime classpath
(`Mage.Player.Seat/target/classpath.txt`), and the card DB
(`python -m fullpod_server.prewarm` = `SeatHost --scan-only`). The app
starts the JVM itself (`seat_engine.py`); reactor jars on the classpath
are swapped for `target/classes`, so `Mage.Sets` is served from its
classes directory, not a 62 MB jar.
