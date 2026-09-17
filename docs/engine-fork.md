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
