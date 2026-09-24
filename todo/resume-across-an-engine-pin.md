# A resume across an engine pin tries the replay and parks read-only only when it diverges, so an engine promotion no longer waits for the box to go quiet

Proposal (2026-09-24), from the question "can a deploy let the old machine's
games drain?" The answer on Fly is no: every strategy replaces the machine,
`kill_timeout` caps at 300 s, and bluegreen/canary refuse machines with a
volume, so a second machine would not even have the users, decks and records
(`docs/deploy-fly.md`). What we have instead is the park-and-resume path
(`docs/game-runtime.md` "A promotion parks live games"): a code promotion
costs a mid-game player a minute of "waiting for the server", not the game.
The one deploy that still ends games is an **engine pin move**, and the
workflow's answer is to wait up to 15 minutes for the box to go quiet, then
fail (`deploy-dev.yml` "Live games on the box"). That wait is the thing in
the way of automating fixes: an engine fix lands whenever nobody is playing,
and a box someone plays on all evening never gets it.

## Why the refusal is stricter than it needs to be

`history.resume_state` reports `engine_changed` when the record's
`engine_pin` differs from the box's, before anything is tried. The reasoning
was "a replay under changed card behaviour can diverge". But the replay
route already *detects* divergence: every recorded answer is matched by
query type and id, every log line compared, and a mismatch parks the game
read-only with `diverged` and the two log lines in `replay_status.json`
(`docs/save-resume.md` phases 2–3). So refusing up front turns "might
diverge" into "certainly lost". Most of our pin moves are one engine commit
on the fork (a mana source counting what it makes, a seat identity fix); a
game that never touched the changed card replays identically. Only an
upstream refresh (`docs/engine-refresh.md`) has a real chance of moving the
RNG call order, and even then the outcome is the same read-only park the
player gets today, reached after a try instead of before one.

## The change

- **Replay route: pin skew is a try, not a refusal.** Drop the
  `engine_changed` branch from `resume_state` for a record that has a seed
  and no CPU seat: it is `resumable`, with `why` saying "Paused — the engine
  was updated since; resume replays the game and checks it holds." Keep the
  code in `RESUME_REASONS`/`shapes.py` for old records and the client, but
  it is no longer produced here.
- **Snapshot route stays strict.** `snapshot.bin` is Java serialization
  against that pin's classes and may not even deserialize
  (`todo/snapshot-every-game.md` "Pin rule stays strict"). `GameRegistry.resume`
  prefers the snapshot when the file is there; across pins it must skip the
  snapshot and take the replay route when the record allows it, and only a
  record that *cannot* replay (CPU seat: moves unrecorded) stays
  `engine_changed`. That is the honest residue: a free-practice game does
  not survive an engine promotion, and the lobby says so.
- **The record says what happened.** `game.resumed` (or whatever the resume
  line is) carries `engine_pin_from` / `engine_pin_to` when they differ, so a
  later "the game went weird after the update" report can be read against
  the pin move, and Health can count cross-pin resumes and how many of them
  diverged. A cross-pin replay that diverges is the existing `diverged`
  park; nothing new to build there.
- **The deploy gate shrinks to the residue.** `/api/status` (and
  `client.py status --json`) add a count of running games that cannot cross
  a pin — today that is games with a CPU seat and no other route. The
  workflow waits only when *that* count is non-zero and the pin moves; LLM
  and table games ride the park-and-resume like a code promotion, and the
  `::notice::` says how many will be replayed across the pin. `--wait-quiet`
  keeps its meaning (the box has no running game) and grows a flag or a
  second counter for "quiet enough to move the pin"; naming is the
  implementer's.
- **The outgoing box's stream line becomes true.** "Server update in progress
  — the game picks up where it left off" was documented as stale when the
  pin moves; now it is right except for the CPU-seat residue, where the
  outgoing box can already tell (it knows its own `cpu_seats`) and writes the
  "this game ends here" form instead.

## Verification

- `resume_survey.py` against two pins: record games on pin A (solo LLM, a
  table, one that casts a card the pin-B commit changes), move the pin, resume
  on B. Expect: untouched games replay and play on; the touched one parks
  `diverged` with the seq named; a CPU-seat game reports `engine_changed`.
- Unit: `resume_state` truth table with `engine_pin` skewed × {seed, cpu_seats,
  snapshot}; the deploy gate's counter from a fixture status.
- The workflow step in `deploy-dev.yml`, re-read against the new counter; the
  `over_live_games` override stays for the residue.
- Docs to update in the finishing commit: `docs/save-resume.md` (reasons and
  their order), `docs/game-runtime.md` "A promotion parks live games",
  `docs/deploy-fly.md` §10, the stale-line note in both.

## Not in scope

A true drain — two machines, games pinned to the machine that owns them with
`fly-replay`, shared state off the volume, the old machine retired when its
game count hits zero — is prod work (B1–B6, `docs/roadmap.md`) and stays
parked with the no-prod decision. This proposal makes the single-machine
path good enough that the drain is not needed for automation.
