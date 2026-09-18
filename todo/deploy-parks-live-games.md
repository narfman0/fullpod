# Deploy parks live games: a promotion pauses what it can resume, and the board picks up by itself

A promotion replaces the one machine; Fly sends SIGINT and the lifespan
shutdown calls `registry.shutdown_all()` (`app.py`), which **aborts** every
game with "Server shut down (dev restart) — start a new game"
(`game.py shutdown_all`). Nothing in the pipeline waits for
`games_running == 0`; only the local `make server` restart refuses. So a
promotion ends every live game, including ones that `pause()` could park
and `POST /api/games/{id}/resume` could continue with the same `game_id`
(`docs/save-resume.md`).

Do:

- **Shutdown parks.** `shutdown_all` calls `pause(reason="Server
  restarting")` per game, not `abort`; `pause` already aborts what can't
  be resumed (CPU seat, unseeded, diverged, engine pin moved —
  `history.resume_state`). Before parking, one chat/log line on the
  stream so every board says "Server update in progress — the game picks
  up where it left off" (or, when it can't: why, and that it ended). Stay
  inside the 20 s bound and the 60 s `kill_timeout`.
- **The client resumes on reconnect.** The socket already reconnects
  (`api.ts` ConnectionState, "↻ reconnecting…"). On reconnecting to a
  stream that ends in `game.parked` with `resume.resumable`, the board
  posts `resume` itself and follows the replay (`replaying` count,
  `replay_status.json`) as "Catching up…", then is live. A second seat
  reconnecting gets 409 "already running — rejoin it" from the route,
  which is the rejoin path. Keep retrying through the engine's boot
  (~45–90 s on the box) and the replay instead of giving up; say why it
  is waiting. Not resumable (the 409 with a reason, or `diverged`): the
  existing "The server no longer has this game — Back to lobby" board,
  with the reason.
- **Promotion knows.** The workflow reads `/api/status.games_running`
  before deploying: with games running and the engine pin moving
  (`engine/mage.pin` differs from `/api/status.version.engine_pin`) it
  says so and waits / asks, because those games end regardless.

Known limits to record in `docs/game-runtime.md` and `docs/deploy-fly.md`
when done: an engine promotion still ends games (`engine_changed` — a
replay under a changed engine can diverge; relaxing that is its own
decision); free-practice games against XMage's CPU are never resumable;
a replay that diverges parks the game read-only, as today.
