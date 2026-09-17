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

| class | role |
|---|---|
| `SeatPlayer extends HumanPlayer` | the seat: everything HumanPlayer does, plus `playManaHandling` taps the obvious source itself (a plain tap-for-mana ability covering a coloured pip still owed, else generic; fixed colours before any-colour; never anything with a real cost), asks only when nothing obvious pays, cancels with a message when nothing can. Floating mana is spent first. |
| `DecisionRenderer` | `PlayerQueryEvent` + live `GameView` → the decision JSON (`action_type`, `response_type`, `choices` with `index`/`id`/`name`, `combat_phase`, `already_attacking`, `incoming_attackers`, `can_block`, `yes_text`/`no_text`, piles, amounts, board/stack/combat/context). All 15 query kinds. |
| `Views` | board, stack, combat and target rendering; short ids from the game's own `ShortIdRegistry`. |
| `GameHost` | one game: created as the engine's tests do it (no table, no room, no remoting); a `PlayerQueryEvent` listener (GameController's job minus the network); answers via `setResponse*` from a non-game thread; batch attackers/blockers answered across the engine's re-asks; decisions recorded to `server_game_events.jsonl` by the collectors; `replay_from` + `hold_through_seq` for resume (the engine's feeder answers the record). API: `awaitDecision`, `chooseAction`, `state`, `rollback`, `concede`, `end`. |
| `SeatHost` | the service: newline-JSON over a loopback socket, many games per JVM, requests handled concurrently. `create_game`, `next_decision`, `choose_action` (`choice` index / short id / yes / no, `attackers`, `blockers`, `amount`, `amounts`, `pile`, `text`), `state`, `rollback`, `concede`, `set` (`offer_mana_sources`, `auto_pay`), `end_game`, `ping`. Prints `SEATHOST_PORT=<n>` when ready; `--scan-only` builds the card DB and exits (image builds). |

Harness (`mvn test -pl Mage.Player.Seat`): a scripted seat vs
`ComputerPlayer7` with bears and with two real commander precons (lands, a
creature cast with **no mana prompt reaching the seat**, an all-attack
confirmed across the engine's re-ask, commanders in the command zone, the
record on disk), undo from turn 3, the socket round trip. Goldens against
the product's fixtures are still to come.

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
