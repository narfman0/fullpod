# The snapshot write holds the answer lock, so every priority stop in a CPU game waits for a whole serialization of the game

Found investigating report `bea1272d66`
(`todo/cpu-think-time-at-a-pod.md` has the capture and how it was
measured). This is an engine change on the fork (`Mage.Player.Seat`,
`GameHost`), plus a number to get from fullpod-dev.

## What happens

`GameHost.maybeSnapshot` queues a write after every top-level question
(priority or a combat declaration) in a game with a CPU seat.
`writeSnapshot` waits for the game thread to park, then serializes the
whole `Game` **inside `synchronized (gameLock)`**. Every `respond*`
takes the same lock (`docs/save-resume.md` "Snapshots"), so:

- **A stop the server auto-passes** (`seat_loop.should_auto_pass`)
  still waits for the whole write before the pass lands. A CPU's turn
  gives the human a priority stop at nearly every step, and each one
  costs a write.
- **A person who answers before the write finishes** waits for the rest
  of it. That is the report's "cast, then 17 s to the mana prompt".
- The write runs on the box's CPUs next to the simulations, so on a
  throttled box it slows the CPU thinks as well.

## Measured (2026-09-22, local, 4 cores, 1536m heap)

- Size: **1.2–4.9 MB** per write in a 4-player Commander game (4 × 100
  cards, three CPUs' retained simulation branches), against the
  170–350 KB of the duel in `todo/snapshot-every-game.md`. It grows with
  the board.
- Cost: 0.45–2.3 s per write on free cores, 0.35 s per MB. At a 25 % CPU
  quota (shared-cpu-4x's baseline) it is **1.68 s per MB, 4.8× slower**.
- A/B, the same human policy (answers after 3 s) with snapshots on and
  off, T1–T37: time that is neither the human answering nor a CPU think
  is **242 s against 23 s**. 284 writes, 251 s in total.
- One 26.7 s wait at T7–T10: 9.4 s of CPU thinks and 24 writes (16.5 s),
  one per auto-passed stop.
- In the report (fullpod-dev, T27, 54 permanents), answers 3–5 s after
  a priority question waited another 16–17 s, which puts the write at
  about 20 s on that box. Get `snapshot.bin`'s size for game
  `14c1083739d5` from the box (if the game wasn't left) to tell a large
  file from a throttled box.

## What to change

In order of payoff per line:

1. **Don't write at a stop that is answered at once.** Debounce: write
   only when the question is still open some time after delivery
   (~1.5 s). Auto-passes and quick answers never pay. The file is then
   at most a few stops stale, which the resume model already accepts
   (the SIGKILL case in `todo/snapshot-every-game.md`).
2. **An answer aborts a write in progress.** Serialize into an
   `OutputStream` wrapper that throws once `abortSnapshot` is set. The
   answer path sets the flag before taking `gameLock`, the write stops
   within milliseconds, the `.tmp` file is discarded and the previous
   `snapshot.bin` stays in place. A snapshot then only completes while
   the person is thinking, when it is free.
3. **At most one completed write per interval** (say 20 s of game time
   or once per turn), since a snapshot at every question is more than
   resume needs.
4. **Smaller files.** Measure what the MBs are before assuming:
   `ComputerPlayer6.root` (a `SimulationNode2` branch of full game copies,
   kept between thinks for `getNextAction`) is serialized for each CPU,
   and its size grows with the board. If it is most of the bytes, clear
   `root` (or make it transient) before the write. The CPU then
   re-thinks its next action after a resume, which costs nothing
   visible.
5. Time every write and every blocked answer, as the `snapshot` and
   `answer_blocked` perf records in `todo/cpu-think-time-at-a-pod.md`.

Harness: extend `SnapshotResumeTest` with an answer given mid-write
(the write aborts, the answer lands, the old file is intact and resumes),
plus a 4-player size probe.

## Bears on

`todo/snapshot-every-game.md` proposes turning the policy on for every
game on the strength of "a saved board is small and does not grow" and
"the write is on the engine's own thread, never the game thread". For a
4-player Commander game the first is off by 10×, and the second is true
of the thread but not the lock. Items 1–2 here should land before that
policy spreads to every game.
