# The engine's 1.5 GB heap runs out on a late four-player board, the game thread dies, and the JVM stays up poisoned

The cause behind matt's "mysterious draw" (`fa5cec13dd`, game
`3f71a2bb3b7c`, turn 28): "Game ended in a draw mysteriously after I cast
an Inferno Titan from exile (castable because of Commune with Lava)."
Expected: "It shouldn't end in a draw for no reason." The reporting half
landed 2026-09-24 (`pin/2026-09-24a`, `docs/engine.md` "The end of a
game", `docs/game-runtime.md` "Lifecycle"): a dead game thread is now an
`engine_died` error on the stream and a paused, resumable game, not a
draw. What is left, here, is the death itself. Diagnosed 2026-09-24 from
the engine's own log, which is *not* gone: `fly logs` keeps ~100 lines,
but the JVM writes `$FULLPOD_HOME/engine/seat-host.log` on the volume
(`docs/app-health.md`), fetched with
`fly ssh sftp get /data/engine/seat-host.log -a fullpod-dev`.

## What the log says (UTC; the game stream is UTC−4)

```
19:10:27  [842] matt puts Inferno Titan onto the Battlefield   (stream)
19:11:32  [843] error TimeoutError                             (stream: 75 s, no RPC answer)
19:21:09  INFO  [main] SeatHost cards scanned in 17980 ms      ← a fresh JVM
19:21:09  [844] game.resumed from_snapshot                     (matt reopened the game)
19:21:39  [877] matt puts Inferno Titan onto the Battlefield
19:21:52  ERROR [GAME 3f71a2bb3b7c] GameHost game thread died: 3f71a2bb3b7c
          java.lang.OutOfMemoryError: Java heap space
            at mage.game.GameState.copy(GameState.java:289)
            at mage.game.GameStates.save            ← GameImpl.bookmarkState
            at mage.players.PlayerImpl.triggerAbility(PlayerImpl.java:1763)
            at mage.game.GameImpl.checkTriggered / checkStateAndTriggered / playPriority
19:21:53  [879] game.finished "Winner: Game is a draw" source: host
19:23:43  ERROR [seat-host-worker] CardRepository … Out of memory   (a new table's deck import)
23:31:52  cards scanned                                        ← another fresh JVM
23:48:07  ERROR [GAME 7d364879e521] GameHost game thread died … OutOfMemoryError
          (and "seat-host-conn" died of the same: Self-suppression not permitted)
```

Six `OutOfMemoryError` lines on 2026-09-23. Nothing is Inferno-Titan- or
from-exile-specific: the trigger going on the stack bookmarks the game
(a deep copy of a 35-permanent four-player board, `GameStates.save`
keeps every bookmark) and that is simply the allocation that found the
heap empty. The first pass (19:10–19:11, no log line) is the same heap
at its ceiling: the JVM thrashing in GC, so the seat host's RPC never
answered and the driver timed out; ten minutes later the JVM had been
replaced. The second death came 43 s after boot, from one resumed game
with three CPU seats — every `perf` record around it is a CPU think
that hit its cap (`nodes` 188–333, `timed_out: true`), and XMage's
`ComputerPlayer6` copies the game per simulated node.

Heap: `FULLPOD_JVM_HEAP_SEAT = "1536m"` on the 4 GB dev machine
(`fly.dev.toml`, owner decision 2026-09-18, sized from a container test
where "a CPU game grew it to 0.98 GB" — an early-turn game). No
`-XX:+ExitOnOutOfMemoryError`, so a JVM that has thrown once plays on
with a dead thread, a dead connection thread, and a card DB that can't
query; the watchdog (`docs/app-health.md` "Engine watchdog") only
restarts a JVM that exits.

## What to do

1. **Measure before sizing.** Reproduce the shape locally with the
   box's ceiling (`FULLPOD_JVM_HEAP_SEAT=1536m`): four seats, three CPU,
   a board of ~35 permanents by turn 25 (`make smoke` / the `pod`
   smoke, or a golden played to turn 28), and record the peak heap
   (`-Xlog:gc*` or `jcmd <pid> GC.heap_info`) — per game, and what one
   CPU think at cap adds. Put the numbers in `docs/engine.md` "Numbers"
   next to the `per game` row, which is wrong today ("tens of MB").
2. **Then the smallest fix that fits the box**, in this order of
   preference: raise the ceiling (4 GB machine; JVM idle 0.9 GB RSS,
   uvicorn 62 MB — say what the rest is for); bound the CPU's memory,
   not only its seconds (a node cap on `SeatCpu`'s think; XMage's own
   `maxNodes`); shrink what a bookmark keeps. Don't spend the task on
   XMage AI internals if the ceiling alone fixes it.
3. **A JVM that hit OOM restarts**: `-XX:+ExitOnOutOfMemoryError` on the
   seat host's command line (`seat_engine.py`), so the existing
   watchdog does the rest (its "engine crashed — restarting" message
   reaches the other tables). Confirm the game that died is paused and
   resumable afterwards, not finished.
4. Once per repeated need: reading the box's engine log is a
   `client.py` subcommand, not an `fly ssh` recipe (AGENTS.md; note it in
   `todo/followups-app-health.md` if it doesn't land here).

Engine lane: one engine task at a time, own `engine/mage` clone, pin and
tag per AGENTS.md; `fly.dev.toml` and `seat_engine.py` changes are
ordinary server changes. Report `fa5cec13dd` belongs to the draw fix
(matt was waiting on the sentence, not on the crash) and is closed with
it; this task's own proof is a board like `3f71a2bb3b7c` played past
turn 28 on the box's heap with no `OutOfMemoryError` in `seat-host.log`.
