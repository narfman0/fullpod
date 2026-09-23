# The snapshot write no longer holds up an answer; what is left is how often it writes and how big the file is

Found investigating report `bea1272d66` (`docs/ai-opponents.md` "Think
time" has the numbers). The stall itself is fixed (2026-09-22,
`docs/save-resume.md` "Snapshots"): a question is written only when it is
still open 1.5 s after it was asked, and any answer aborts a write in
progress, leaving the previous file. Every write is a perf record
(`snapshot`: seq, bytes, ms, aborted), so Health and a report say what
the snapshot cost. This file is the rest. Engine work is on the fork
(`Mage.Player.Seat`, `GameHost`).

## What is left

1. **At most one completed write per interval** (say 20 s of game time,
   or once per turn). A person who is thinking gets a write at every
   question they hold open past 1.5 s, which is more than resume needs,
   and each one competes with nothing but still spends CPU on a
   throttled box.
2. **A person who always answers after 1.5 s but before the write ends**
   aborts every write and gets no new file until one question stays open
   long enough. On a starved box (1.68 s a MB, a 5 MB file) that is most
   answers: at a 25 % CPU quota, 19 of 20 writes were aborted (2026-09-22,
   `docs/ai-opponents.md` "Think time"). The interval in item 1, or
   writing in the background from a copy, would bound how stale the file
   gets; the `snapshot` records' `aborted` count per game on fullpod-dev
   says how often it happens there.
3. **Smaller files.** Measure what the MBs are before assuming:
   `ComputerPlayer6.root` (a `SimulationNode2` branch of full game copies,
   kept between thinks for `getNextAction`) is serialized for each CPU,
   and its size grows with the board. If it is most of the bytes, clear
   `root` (or make it transient) before the write; the CPU then re-thinks
   its next action after a resume, which costs nothing visible. The
   4-player files measured 1.2–4.9 MB locally (1.6–2.7 MB by turn 36
   after the change); the report's game on fullpod-dev (`14c1083739d5`) may be
   larger — its `snapshot.bin` size, if the game wasn't left, tells.
4. Harness: `SnapshotResumeTest` with an answer given mid-write on a
   live host (the unit test aborts `Snapshot.write` directly), and a
   4-player size probe.

## Bears on

`todo/snapshot-every-game.md` proposes turning the policy on for every
game on the strength of "a saved board is small and does not grow". For
a 4-player Commander game that is off by 10×; the debounce makes the
write free for the table, but items 1 and 3 should land before the
policy spreads to every game.
