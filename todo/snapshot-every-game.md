# Snapshot every game: park fast on idle or leave, survive any box going down, and make a game portable between machines

Investigation (2026-09-20, after `docs/save-resume.md` "Snapshots" landed for
games with an XMage-AI seat). The question: when should a game be serialized,
can the existing idle/leave criteria trigger it, what happens at a promotion,
how big is a saved board, and does the answer hold with more than one server.

## Measured: a saved board is small and does not grow

`SizeProbe` (scratch, on the seat harness): two Commander precons
(Upgrades Unleashed vs Science!), the snapshot policy on, one write per
top-level question.

| game | turn 1 | turn 5 | turn 10 | turn 14 | write |
|---|---|---|---|---|---|
| two seats (no CPU) | 169 KB | 170 KB | 175 KB | 182 KB (201 KB at T21) | 24–33 ms |
| seat vs CPU | 169 KB | 326 KB | 342 KB | 346 KB | 75–90 ms |

Gzip'd Java serialization; the 200 card objects of the two decks are the
bulk, so the size is set by the decklists and barely moves with the board
(15 permanents by turn 10). The CPU's simulation tree (`ComputerPlayer6.root`)
is the other 150 KB and stays flat too. The e2e game was 295 KB at turn 3, the
bears duel 82 KB. Disk: a 30-turn game writes maybe 500 questions × 350 KB =
175 MB over its life into one file that is overwritten in place, on a 10 GB
volume; the write is on the engine's own thread, never the game thread.
**Nothing here argues for snapshotting less than every question.** That
held for two seats. A 4-player Commander game measured 1.2–4.9 MB a board
and 0.45–2.3 s a write, and every answer waited on the lock the write held
(report `bea1272d66`, 2026-09-22), so the engine now writes a question only
when it is still open 1.5 s after it was asked, and any answer aborts a
write in progress (`docs/save-resume.md` "The write never holds up an
answer"). "Every question" is therefore every question held open past the
debounce; what the cadence still needs is
`todo/snapshot-write-stalls-the-table.md`.

## Scenario by scenario

**The snapshot is already the trigger.** With the policy on, the file on the
volume is a few top-level questions stale at worst (the debounce and the
abort above; a resume asks the question it was written at), so idle,
leave, abandon, pause, shutdown and a SIGKILL all "trigger" nothing — they
find the board already saved. A snapshot taken *on* those events would be
worse, not better: if the person is mid-cast the game thread is parked on a
nested question, and a board saved there resumes a half-done action (that is
why the policy skips those). The only thing an event should do is *stop
writing* and let the resume model see the file. So:

- **Idle / leave (existing criteria, `docs/game-runtime.md` Lifecycle).**
  Disconnect grace 90 s at a table (auto-pass), solo abandon after 60 min
  → `pause`, which parks a resumable game. Nothing to add for CPU games
  today. What the snapshot *changes* is the cost of parking: resume is one
  `create_game` on the always-hot engine (0.3 s in the e2e), not a replay
  of N decisions and not a JVM boot. So the solo window can shrink — park a
  solo game a few minutes after its last socket closes instead of an hour —
  and a parked game is the cheapest state a game can be in (no pilot task,
  no engine seat, no LLM spend, nothing for `_abandon` to babysit). That in
  turn makes the keepalive (`deploy-fly.md` "Idle → $0", held while any game
  runs so a dark phone doesn't lose it) optional: with parking cheap and
  exact, a dark phone's game parks in minutes and the box may autostop;
  the price is the ~60–90 s cold boot on return. Owner's call; the plumbing
  is the same either way.
- **Promotion / server coming down.** `shutdown_all` already pauses (parks)
  every resumable game inside Fly's 60 s `kill_timeout`; with the policy on
  the board is on the volume before SIGTERM arrives, so the park is a
  `game.parked` line and `end_game` — no serialization in the shutdown
  path, which is what keeps it inside the bound. A promotion replaces the
  one machine and reattaches the same volume (`/data` = `FULLPOD_HOME`), so
  the new box finds `snapshot.bin` next to the record. **Pin rule stays
  strict**: a snapshot is Java serialization against that pin's classes; a
  cross-pin resume must be refused (`engine_changed`) as it is — stricter
  than replay, which merely *might* diverge; a snapshot from another pin
  may not even deserialize. An engine promotion therefore still ends live
  games; only a code promotion preserves them.
- **The one timing hole**: the write is asynchronous and behind the
  debounce, so the file lags the open question. `end()`, every answer,
  rollback, take-back and concede abort a write in flight before taking the
  lock (2026-09-22): the temp file is deleted and the previous `snapshot.bin`
  stays (a completed write is moved into place atomically; a reader never
  sees a partial one — the SIGKILL in the e2e's first run left
  `snapshot.bin.tmp` behind and the old file intact). So a SIGTERM-driven
  `end_game`, like a SIGKILL, keeps the last *completed* write: the resume
  re-asks the question that write was taken at, and the answers given since
  are lost. That is the whole exposure; how many answers that can be is what
  `todo/snapshot-write-stalls-the-table.md` bounds.
- **Tie it to the game (provenance).** `game.created.snapshot` says the
  policy is on. Add, on `game.parked` (and the shutdown park), what the
  engine's `snapshot` status says — `saved: {seq, turn, bytes}` — so History
  can say "Resume · turn 7" and a resume can assert the file matches the
  record (seq ≤ the record's last question). Cheap: one `snapshot` call in
  `pause` before `end_game`.

## Generalize: the policy on for every game

Today `snapshot: true` only for games with a CPU seat. Turn it on for all —
the `snapshots` property in `xmage_game.py` becomes `True` — and let
`GameRegistry.resume` prefer the snapshot whenever the file is there (it
already does). Replay stays as the reproducibility tool (goldens, undo to any
point, bug reports, the resume of a record whose snapshot is missing or
refused) — not deleted, demoted. Gains: every resume instant and exact;
`_record_span`, the hold and `replay_status.json` off the resume path;
`diverged` becomes rare (only replay-route resumes); parking cheap enough for
the idle changes above. Cost: engine background CPU per question held open
past the debounce (25–90 ms a write for two seats, 0.45–2.3 s for a 4-player
board) and the disk churn above. Health: split `resumed` by mechanism.

Verification before flipping: `resume_survey.py` with the policy on for LLM
games — pause/resume at T4/T7/T9, solo and tables, and the swap case; the
e2e in both modes.

## More than one server

Two shapes, different answers:

- **Two apps on the box or on Fly (dev, prod, a colleague's session)**:
  separate `FULLPOD_HOME`s and volumes; a game belongs to the home whose
  engine wrote it. Nothing to do — `multi-agent.md` already keeps them apart.
- **One app on two machines** (a second region, or scaling out — parked,
  B1–B6): Fly volumes are single-host, so a game dir lives on one machine
  and only that machine can resume it; the proxy does not know which.
  The snapshot is what makes the game **portable**: a game is its dir
  (record + `snapshot.bin` + decks), and any machine on the same engine pin
  can pick it up. So the general design is: keep the local write at every
  question; on park (idle, leave, shutdown) copy the game dir to shared
  object storage (Tigris, S3-compatible, already in the Fly plan for
  replays) under the game id; `resume` on any machine pulls it down if the
  local dir is absent or older; while live, sync the dir every couple of
  minutes so a machine that dies without parking loses minutes, not the
  game. Sizes make this easy (350 KB a board, a few MB a game dir).
  Engine-pin skew between machines during a rolling deploy is the same
  strict rule: the resume refuses, the board says so, the game waits for a
  machine on its pin.
- **Not needed** (and not proposed): a snapshot that resumes on a *different*
  pin. That would need a state format independent of XMage's classes — the
  "record + replay" route is that format, which is exactly why replay stays.

## Order

1. Policy on for every game; `saved` on `game.parked`; Health split.
   Survey + e2e in both modes. Half a day.
2. Solo park window down (owner picks the number); keepalive decision.
3. Object-storage sync of parked game dirs — only with B1–B6, since it is a
   prod concern and Tigris is not set up on dev.
