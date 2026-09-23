# CPU opponents take up to 18 s per window each, so a 4-player game waits about a minute after every spell

Report `bea1272d66` (fullpod-dev, matt, 2026-09-22, game
`14c1083739d5`, 4-player Commander against three XMage CPU seats, turn
27, 54 permanents on the table, Android Chrome, pin `3ab59c0`):

> Game takes too long between actions
>
> Expected: Less time between me submitting an action and the game
> state updating and getting back to my turn

Two things make the wait: the CPUs' 18 s think cap, and the snapshot
write that holds the answer lock (`todo/snapshot-write-stalls-the-table.md`).
This file is the think cap, the instrumentation that makes a slow game
say why, and naming who the table is waiting on. The snapshot is its own
file. Letting a table change the cap is `todo/cpu-speed-setting.md`.

## What the capture shows

All on matt's own T27 main phase. The wait depends on **how fast he
answered**, which a CPU think can't explain:

| question | answered after | then waited |
|---|---|---|
| priority, pass (933) | 2.5 s | 59.8 s |
| priority, pass (936) | 71.9 s | 4.1 s |
| priority, pass (939) | 39.3 s | 6.4 s |
| priority, pass (942) | 3.7 s | 50.1 s |
| priority, cast Titania (945) | 5.3 s | 17.4 s, to its first mana prompt |
| priority, pass on Titania's trigger (968) | 2.7 s | 54.9 s |
| priority, tap Vernal Fen (973) | 3.1 s | 16.3 s, to the colour choice |

Nobody gets priority between a cast and its payment, or between a mana
ability and its colour choice, so no CPU think can happen in the ~17 s
rows. The one thing that holds the game there is the snapshot writer:
`GameHost.writeSnapshot` serializes the whole `Game` under `gameLock`
after every top-level question, and every `respond*` takes the same lock.
An answer given while the write is still running waits for the rest of
it. The passes answered after 39–72 s found the write finished, and the
three CPU passes plus the trigger took 4–6 s. The passes answered within
3 s waited 50–60 s: the rest of the write, the CPU thinks, and the writes
at stops the server auto-passed. The capture can't split those, and the
box keeps nothing that could: the engine record
(`server_game_events.jsonl`) has no timestamps, and the seat JVM has no
log4j config, so `ComputerPlayer6`'s "AI player thinks too long" warning
is dropped (`log4j:WARN No appenders`).

## Measured locally (2026-09-22)

A worktree server with its own engine clone built at the pin (the main
checkout's `engine/mage/*/target/classes` predate `pin/2026-09-20a`: their
SeatHost answers `unknown cmd: snapshot`). Settings as on fullpod-dev:
`FULLPOD_JVM_HEAP_SEAT=1536m`, server and JVM pinned to 4 cores (`taskset`,
matching shared-cpu-4x). Instrumentation, none of it in the repo:
`JAVA_TOOL_OPTIONS` with `-Dlog4j.configuration` (`ComputerPlayer6` at
DEBUG gives `maxThink:` at the start of each think and `Nodes calculated`
or the timeout warning at the end), `-Xlog:gc*` and JFR, plus the SeatHost
`snapshot` command polled every 250 ms (seq, bytes, ms of each write).
Each game had three random-precon CPU seats (skill 6), driven through the
headless client.

| run | human seat | turns | what it is for |
|---|---|---|---|
| A | random policy, instant answers | 1–31 | the think distribution |
| B | random policy, answers after 3 s | 1–37 (49 permanents) | answering like a person |
| C | as B, snapshots off | 1–37 | A/B for the snapshot |
| D | instant answers, 25 % CPU quota for 200 s at T20–21 | 20–21 | a starved box |

**CPU thinks** (447–599 a game): p50 10–80 ms, p90 0.7–1.4 s. 1–1.5 %
of thinks run to the 18 s cap (4–9 a game, from about turn 14 on), and
those make up ~45 % of all think time (C: 9 × 18 s of 353 s). No think
got near the 5,000-node limit: on a big board each node is a full game
copy, so the clock runs out first. Capping at 3 s would have cut total
think time from 322–353 s to 155–218 s a game. A timed-out simulation
sees the interrupt within 5 ms, so there are no leaked threads. GC is
fine: no full GC, longest pause 98 ms, heap after GC at most 787 MB of
1,536.

**Snapshots**: 1.2–4.9 MB per write in a 4-player game, not the 350 KB of
a duel (`todo/snapshot-every-game.md`), taking 0.45–2.3 s each. Run B
wrote 284 of them, 251 s in total. A/B over T1–T37, with wall time minus
the human's answering minus CPU thinks as "everything else": **242 s with
snapshots, 23 s without** (6.7 s against 0.6 s per turn). One
26.7 s wait at T7–T10 was 9.4 s of CPU thinks and **24 snapshot writes
(16.5 s)**, one at each priority stop the server auto-passed for the
human.

**Starved box** (D, `systemd-run` scope at `CPUQuota=25%`, which is
shared-cpu-4x's baseline of 4 × 6.25 %): a snapshot write goes from
0.35 to 1.68 s per MB (4.8×), and 7 of 16 thinks hit the 18 s cap (p50
14.4 s). Three CPUs at the cap is 54 s per window, the report's 50–60 s
rows. For a 17–22 s write at 1.68 s/MB, the report's snapshot would be
~12 MB, or the box was throttled harder than 25 %. Its size is the next
number to get: `snapshot.bin` in the game dir on the box, if the game
wasn't left.

## Causes, ranked

1. **Snapshot writes stall the table** at every human priority stop,
   auto-passed ones included, and an answer given during a write waits
   for all of it. That accounts for the 16–17 s rows and for the
   difference between fast and slow answers. It grows with the board, is
   5× slower on a throttled box, and competes with the simulations for the
   same CPUs. Its own file: `todo/snapshot-write-stalls-the-table.md`.
2. **The 18 s think cap** (`skill` 6 → `maxThinkTimeSecs` = 3 × 6) with
   three CPUs per window. Rare on 4 free cores, but on a starved box
   about half of all thinks run to the cap.
3. **Starvation amplifies both.** Fly shared vCPUs throttle once their
   burst balance is spent, and an 18 s simulation pins a core. The
   simulation pool (`ComputerPlayer6.threadPoolSimulations`, 5 threads)
   and `SimulationNode2.nodeCount` are static, so every game in the JVM
   shares them. A think queued behind other games' thinks spends its cap
   in the queue, because `task.get` starts timing when the think is
   submitted.

Ruled out: GC, and leaked simulations.

## What to build

### 1. Cap the think (server-only, today's pin)

`create_game`'s seat `skill` already reaches the constructor:
`GameHost` builds `new ComputerPlayer7(name, range, skill > 0 ? skill : 6)`,
and `ComputerPlayer6` sets `maxDepth = max(4, skill)` and
`maxThinkTimeSecs = 3 × skill`. `xmage_game.py` sends `"skill": 6`.
**Send 1**: a 3 s cap and depth 4, so a 4-player window is at most 9 s
of thinking even on a starved box, and runs B and C would have lost about
half their think time. Weaker play is accepted (`AGENTS.md`). A resumed
game keeps the cap its snapshot was written with, because `adopt` ignores
the spec's skill. Record the skill on `game.created` so a report shows it.

`setMaxThinkTimeSecs` is public on `ComputerPlayer6`, but nothing reaches
it: SeatHost's `set` resolves human seats only. A cap below 3 s, or one
that changes mid-game, needs the fork change in step 2 (and
`todo/cpu-speed-setting.md`).

### 2. Hooks: a slow game says why (fork, `Mage.Player.Seat` only)

No edit to upstream files. The seat module gets a CPU player of its own
and a per-game perf buffer:

- **`mage.player.seat.SeatCpu extends ComputerPlayer7`**, which `GameHost`
  builds for `kind: cpu`:
  - `addActionsTimed()` (protected): times `super`, reads
    `SimulationNode2.getCount()`, and sets `timed_out` when the think ran
    to `maxThinkTimeSecs`. While it runs, `thinkingSince` is set (volatile)
    for `busy` below.
  - `priority(Game)`: the CPU's whole window (think + act), as
    `cpu_window`.
  - `setMaxThinkSecs(int)` and `setMaxDepth(int)` for step 1's field and
    the speed setting. A copy constructor that carries `maxThinkTimeSecs`
    and `maxNodes`: `ComputerPlayer6`'s drops them, so a copy has a 0 s cap.
    Harmless today, since only the live player thinks, but a trap.
  - A snapshot written before this change holds plain `ComputerPlayer7`s.
    `adopt` keeps them (no perf records for those seats) and re-applies
    the spec's cap through `setMaxThinkTimeSecs`.
- **`GameHost`**: a bounded ring (256) of perf records.
  `writeSnapshot` adds its seq, bytes and ms, plus how long it waited
  for the game thread to park. Each `respond*` times its
  `synchronized (gameLock)` entry and records `answer_blocked` over
  100 ms. `finish()` drains the ring onto every `next_decision`,
  `choose_action` and `state` reply as `perf: [...]`, the way it drains
  `recent_chat`. A `next_decision` that times out with no question adds
  `busy`:

  ```json
  {"perf": [
    {"kind": "cpu_think", "seat": "AI-2", "turn": 27, "step": "PRECOMBAT_MAIN",
     "ms": 18003, "cap_s": 18, "timed_out": true, "nodes": 212, "depth": 6,
     "permanents": 54, "stack": 1, "at": 1789942700123},
    {"kind": "cpu_window", "seat": "AI-2", "ms": 18150, "thinks": 1},
    {"kind": "snapshot", "seq": 735, "bytes": 4839120, "ms": 21340, "park_wait_ms": 12},
    {"kind": "answer_blocked", "seat": "You", "ms": 16200, "by": "snapshot"}
   ],
   "busy": {"seat": "AI-2", "kind": "cpu_think", "since_ms": 6400}}
  ```
- **Server**: `xmage_game.py` appends each record to the stream as an
  `engine.perf` event (the stream stays the one record; Replay and the
  log ignore it) and `busy` as `engine.busy`. `health.py` rolls
  `engine.perf` up per game (think p50/p90/max, timeouts, snapshot
  p50/max ms and MB, answer-blocked total). Health's decision clock gets
  an `xmage-cpu` row: `cpu_window` ms is the CPU seats' `decision_ms`,
  next to the pilots'. New anomalies: "CPU thinks hit the cap N times"
  and "snapshot write > 5 s". `reports.py` adds `perf` to a capture: the
  game's last 100 records and the per-seat rollup. A report like this one
  then carries its answer.
- **Now, no fork change**: give the seat JVM a log4j config
  (`-Dlog4j.configuration` in `seat_engine.py`, WARN for
  `mage.player.ai` into `seat-host.log`) so the "thinks too long"
  warnings (player, battlefield size, stack, freeze chain) land on the
  box.

### 3. Say who is thinking

Checked: a solo game's waiting bar never names a CPU.
`useGameRecord.waitingOn` is built from `decision.waiting`, which only
human seats produce, so a wait on a CPU always reads "Waiting for the
opponent…". With `engine.busy` from step 2, the bar reads "Waiting for
Riku of Two Reflections (CPU)… 12 s" (or "Saving the game…" for a
snapshot, until the snapshot file removes that wait).

## Order

1. `skill` 1 and the log4j config: server-only, same pin. Replay a
   4-player game on a CPU-quota'd box and check windows stay under ~10 s.
2. `SeatCpu` + perf ring + `engine.perf` / `engine.busy`: one pin bump
   (goldens re-recorded). The snapshot fixes can land on the same bump.
3. Waiting bar names the seat.

## Not this

- Not our LLM pilots, which have their own clock. These are free XMage
  CPU seats.
- Not a smarter AI.
