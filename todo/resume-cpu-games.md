# Resume games with an XMage-AI seat: snapshot the engine state instead of replaying it

Today a server restart or a Fly autostop ends every "Free practice" game
(`history.resume_state` reason `cpu_seat`): the replay feeder recreates a
game from the seed and the recorded decisions, and `ComputerPlayer7`'s
choices are neither recorded (they never go through a query event) nor
reproducible (its simulations are time-bounded, `task.get(maxThink,
SECONDS)` in `ComputerPlayer6`, and draw from the shared generator on
their own threads). Recording the CPU at the `Player` interface and
replaying it through a scripted player was looked at again on 2026-09-20
and is the wrong tool: ~40 decision methods to intercept, the ability-
identity problem the feeder already hit once, and every game-thread RNG
draw the CPU makes (`announceX`) would have to be replayed *and*
consumed to keep the seeded stream aligned.

The right tool is the one XMage already uses for rollback: **copy the
state and re-enter the turn loop.** `GameImpl` is written for it —
`readObject` rebuilds the event sources and bookmarks after
deserialization, `GameController.saveGame` in the old server writes the
whole `Game` with `ObjectOutputStream`, `rollbackTurnsExecution` restores
a `GameState` copy taken at the start of the turn and plays on, and
`GameImpl.resume()` → `Turn.resumePlay` → `Phase.resumePlay` continues
from the state's current phase and step. A CPU seat needs no history to
carry on from a state; an LLM seat rebuilds its context from the board
already. Nothing about the seat engine (`GameHost` builds the game the
way tests do; no table, session or user to rebind) stands in the way any
more — that was the old server's problem.

## Engine (fork, one commit, its own clone)

- `snapshot {game_id}` on the seat host: while a seat's question is open
  (the game thread is parked in `HumanPlayer`), serialize the `Game` plus
  what its transients lose — the game seq, the short-id registry's
  assignments (`ShortIdRegistry` is not `Serializable`; write its map),
  the log dir — to `<gameLogDir>/snapshot.bin`. Take it on every question
  the server asks for, or on demand from `pause`; measure the cost
  (bytes, ms) on a turn-10 Commander board and pick.
- `create_game {…, snapshot_from: path}`: deserialize instead of
  building; rehydrate — `HumanPlayer.response` and `ComputerPlayer`'s
  `final transient` lists need a `readObject` (or fresh instances via the
  copy constructors, which keep the player id); re-register the query
  and table listeners; `game.resume()` on the game thread instead of
  `game.start()`. The seats are the deserialized players; `Views` and
  `DecisionRenderer` take the restored registry.
- **Swap a CPU seat for an LLM seat** at resume (the owner's second ask):
  `new SeatPlayer(cpuPlayer)` through `HumanPlayer(PlayerImpl,
  PlayerResponse)` — the copy constructor keeps the id, so every
  permanent's controller still resolves — put into `state.getPlayers()`
  in the CPU's place, `human = true`. This is how `ComputerPlayer6`
  already turns humans into `SimulatedPlayer2` for its simulations, in
  the other direction. Config: a seat spec `kind: seat` for a name the
  snapshot holds as a CPU.
- Harness golden: play a scripted seat vs the CPU to turn N, snapshot
  while a question is open, end the game, load the snapshot into a new
  `GameHost`, resume, play three more turns with no error; the board at
  the first resumed question equals the board at the pause. Same test
  with the CPU swapped for a second scripted seat.
- Which state to resume from: the live one (mid-turn, at the open
  question — what `resume()` is for) first; the turn-start rollback copy
  (`gameStatesRollBack`) is the fallback if mid-step resume misbehaves,
  at the cost of replaying the turn.

## Server

- Snapshot games with a CPU seat on pause, on the solo abandon window,
  and on shutdown (the dev-restart path that aborts games today); a
  snapshot next to the record makes the game `paused · resumable` with
  a new provenance mark on `game.created`/`game.parked` (`snapshot`),
  read by `history.resume_state` before the `cpu_seat` refusal.
- `GameRegistry.resume` for a snapshot game: `create_game` with
  `snapshot_from`, no `replay_from`/hold, seats rebuilt from
  `game.created` as today; `game.resumed` carries `from_snapshot: true`
  and the client's waiting line says "Resuming…" instead of counting
  replayed decisions. Engine pin must match, as for replay.
- Resume choice for a CPU game: keep the CPU, or "Continue against an
  LLM opponent" (needs a gameplan for the CPU's deck — the registry
  has one when the deck is a golden; else generate as for a new AI
  seat). Model policy unchanged: Haiku.
- Health: `resumed` counts split by mechanism (replay / snapshot).

## Verify

`server/tests/e2e/resume.py` gains a CPU-seat case: play to turn 3,
SIGKILL the server, resume, play on. Numbers to record in
`docs/save-resume.md`: snapshot size and time at turns 3/10/20, resume
time, and whether the mid-turn resume ever had to fall back.
