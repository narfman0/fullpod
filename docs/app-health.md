# App health — design (as built, 2026-09-15)

For the testing days: from a phone, in under 30 seconds, is the box
healthy, what is running, is anything stuck — and for every game that went
wrong, a trace afterwards. Server: `oplog.py` (structured log), `health.py`
(health / metrics / alerts / reports), the ops loop in `app.py`; client:
`Health.tsx` at the top of Admin, the owner banner in the lobby, "Report"
on the board and in History.

Nothing here is a new source of truth. Everything is computed from what
already existed: the in-memory games, the persisted event streams, the
pilots' `<user>_llm.jsonl` logs, the usage ledger, the warm pool's own
counters.

## Structured server log

`oplog.configure()` (called once by `create_app`) puts a JSON formatter on
the root logger: one line per record, `{"ts","level","logger",…}`, with
either `"msg"` (a plain `logger.info`) or `"event"` plus fields
(`log_event(logger, "game.ready", game_id=…, setup_seconds=…)`).
Exceptions carry `"exc"` with the traceback. uvicorn's own loggers keep
their text format; `FULLPOD_LOG_FORMAT=text` switches ours to one text line
with `k=v` fields for a terminal.

Before this, `fullpod_server.*` INFO records went nowhere: uvicorn only
configures its own loggers, so the root's last-resort handler dropped
everything below WARNING.

Events emitted (grep `"event":`):

| event | where | fields |
|---|---|---|
| `game.create` | registry | game_id, owner, humans, ai (cpu/llm per seat) |
| `game.created` / `game.ready` / `game.finished` / `game.aborted` | `EventStream.append` | game_id, setup_seconds, result, seconds, seq |
| `game.error` (WARN) | every `error` event | game_id, seat, message |
| `game.crashed` (ERROR) | driver exception | game_id, error + traceback |
| `game.stuck` (ERROR) | ops loop | game_id, quiet_s |
| `pool.spawned` / `pool.take` / `pool.starved` (WARN) | warm pool | kind, user, seconds, cold_spawns |
| `pilot.llm_error` (WARN) | pilot log tail | game_id, seat, n, error_type, message |
| `process.log` (WARN) | per-game tee | game_id, file, line |
| `engine.ready` / `engine.exited` (ERROR) / `engine.restarted` / `engine.games_aborted` | engine + watchdog | pid, port, returncode, restarts |
| `budget.refused` (WARN) | `_check_budget` | scope, user |
| `report.filed` (WARN) | `POST /api/reports` | game_id, user, report_id, note |
| `digest.sent` | ops loop | date, sender |

The **process-log tee** (`XMageGame._tee_process_logs`) tails each game's
`observer.log`, `human-bridge.log`, `ai-pilot-*.log` and `*_bridge.log`
every 5 s and forwards lines matching `ERROR|Exception|Traceback|FATAL`,
minus known JVM noise (native-access nags, missing sound files, JavaFX
module warnings, "Ping failed"), capped at 20 lines per file per game
(`process.log.muted` marks the cap). The files stay on disk untouched.

`oplog.recent` keeps the last 50 WARN+ records in memory for the health
page; `errors_10m` counts them.

## `GET /api/admin/health` (owner)

`health.health()`:

- **engine**: `_status()`'s state plus `XMageServer.info()` — pid,
  returncode, port, started_at, uptime, `restarts` (boots after the first),
  the heap flags, and the pool: alive observers / human bridges / AI
  bridges, spawns in flight, last spawn, `cold_spawns` + `last_cold_spawn`,
  spawn failures, ready.
- **pool_starved**: a cold spawn in the last 15 minutes (a game found the
  pool empty and paid the JVM boot itself).
- **disk**: `shutil.disk_usage` of the games dir; `low` under 1 GB.
- **games**: one row per game the registry holds (`game_row`): seat
  labels, which human seats have a socket, turn (last "— Turn N" message),
  age, last-event age, `waiting_on` (seats with a pending decision),
  `errors`, `usd` (ledger), pilot counters from the driver
  (`XMageGame.health()`: LLM calls / errors / gave-up per pilot seat, CPU
  seats), and `stuck`.
- **recent_errors** / **errors_10m**: the ring buffer.
- plus `alerts` (below), the usage summary, and the last paste-sender
  notices (the digest when there is no mail provider).

**Stuck** = running, no event for `FULLPOD_STUCK_S` (default 300) and no
pending decision for a human seat. A person thinking about blocks for ten
minutes is not a bug; a game where the engine or a pilot owes the next
move and nothing has happened is. The ops loop appends one `error` event
(`{"stuck": true}`) to such a game — once, `Game.stuck_flagged` — so the
log, the health row and the history summary all show it; the game itself
is left alone (the person can still leave it).

## `GET /api/admin/metrics?days=14` (owner)

`health.metrics()` walks `history.list_games()` for the window (its
per-file cache makes this cheap) and the pilots' logs
(`health.pilot_stats`, cached the same way), and rolls up by UTC day:

- games started / finished / aborted / interrupted (unfinished and not
  live: died with a server process) / stuck;
- **TTFD** median and p90 — "Table ready in Ns", created → first human
  decision (`summarize_game` now carries `ttfd`, `errors`, `llm_errors`,
  `stuck`; the lobby ignores them);
- LLM calls, errors and error rate; **invalid-action rate** — a
  `choose_action` tool call whose result carried `error` (the engine
  rejected the pilot's choice), per day and **per model** (`CLAUDE.md`'s
  tracked metric; the model comes from the pilot log's `game_start`);
- median pilot **latency**: time from the previous pilot log line to an
  `llm_response`, i.e. the LLM round trip;
- $ and $ per game (ledger, by game_id); cache hit rate from the ledger's
  pilot rows (cache_read / prompt tokens);
- **anomalies**: the recent games that were interrupted, stuck, had LLM
  errors, took > 20 s to first decision, or had other `error` events, with
  the reasons — linked to Replay from the Health panel.

## Watchdog and ops loop

`_ops_loop` runs every `FULLPOD_OPS_INTERVAL_S` (5 s) for the life of the
app, each step guarded so one failure can't stop the others:

1. **Engine watchdog**: `XMageServer.exited` (started once, JVM gone) →
   `engine.exited`, every running game is aborted with "The game engine
   crashed — it is being restarted; start a new game" (their observers
   and bridges were logged in to the dead server), the old warm pool is
   stopped, `server.start()` again (`restarts` += 1, a new pool), with
   exponential backoff on failure (10 s · 2ⁿ, capped at 5 min). Verified
   by `kill -9` on the JVM: abort + restart + pool refill in ~10 s.
2. **Stuck detector** (above).
3. **Daily digest**: after `FULLPOD_DIGEST_HOUR` UTC (default 8; empty
   disables), once per date (recorded in the document store, so restarts
   don't resend): the two most recent days of `metrics()` plus spend and
   anomalies, sent through the magic-link sender — Resend when configured
   (`Sender.notify`), else logged and kept on the Admin page (`PasteSender`
   notices).

`FULLPOD_SENTRY_DSN` initialises `sentry_sdk` when it is installed (not a
dependency); unhandled exceptions then also go there.

## Owner alerts

`health.alerts()` → `GET /api/admin/alerts` (also inside `/health`). The
lobby polls it every 30 s for the owner and shows the pills at the bottom
(tap → Admin): engine down; engine restarted since boot; N games stuck;
pool starved; disk under 1 GB; cache hit rate regressed (the ledger's
existing `cache_warning`); daily budget ≥ 80% / reached; ≥ 5 server
warnings in 10 minutes.

## Report a problem (capture, 2026-09-16)

The first half of the feedback queue (TODO "Feedback queue"): the app's
job is to keep the report and the game state and expose them well. This
is the capture; the lifecycle/queue API is still open.

"Report" on the board header and on every History row, "Send an idea" on
the lobby's account bar → a sheet (`report.tsx`, replacing
`window.prompt`): what happened / what you expected, a category chip
(*rules* · *ui* · *opponent* · *stuck* · *idea*), the cards involved
(chips prefilled from the pending decision's option names, then the
board; free text for others). Attached without asking: **where the
reporter was** — the newest event seq shown, the pending `request_id`
and `kind`, the decision's context — and the console tail (the last 30
`console.error/warn` and uncaught errors, wrapped once in `main.tsx`).
`openReport()` is a module-level call and `<ReportHost>` is mounted once
per screen, so a History row doesn't thread a sheet through its props.

`POST /api/reports {game_id?, seat?, note, expected?, category?, cards?,
event_seq?, request_id?, kind?, context?, console?}`. The server adds:
the events window (50 events ending at `event_seq` when given — a report
filed after the fact points at its moment — from memory for a live game,
`events.jsonl` otherwise), the pending decisions with their seats,
`step` (`reports.report_step`: the client's position plus turn/phase
parsed from the context), `links` (`report_links`: the replay at the
step from the reporter's seat, the full event stream, the game record,
the game dir and its engine record — spelled out so a consumer composes
nothing) and `provenance` (`report_provenance`: the
`game.created` record — seed, engine pin, seats, deck hashes — the decks
by seat, and the `.dck` lists the engine loaded, i.e. what a resume-based
reproduction needs). No game → an idea with none of that. Only a
participant (or the owner) may report a game.

Stored as `<data_root>/reports/<id>.json` so a report **outlives the
game's logs** (`reports.py`); `sweep_reports` deletes *closed* ones
(`fixed` / `not_a_bug` / `duplicate`, and lifecycle-less legacy files)
`FULLPOD_REPORT_KEEP_DAYS` (90; 0 = keep) after their last change, from
the ops loop once a day; open reports stay. Reports filed before this
under `<game_dir>/reports/` are still listed and readable. The record
carries `user_id` and a `reporter` display name — never an email. `GET /api/admin/reports` (newest first, without events /
provenance / console), `GET /api/admin/reports/{id}` (everything; the
old `/{game_id}/{id}` route still serves the legacy files).

**Replay at step**: `#replay/<game_id>?at=<event_seq>&pov=<seat>` opens
the replay scrubbed to the last board at or before that event, from the
reporter's seat — `App.tsx` routes the hash, `Replay` jumps once when the
stream arrives. The Health panel's report rows show the category, the
step (turn · phase · decision kind), expected, cards, and that link; the
"Trace" toggle shows the pending decision, console, provenance and
events inline.

## The report queue (2026-09-16)

The seam (TODO "Feedback queue", decision: decouple): the app keeps a
lifecycle it never drives. A consumer outside the app — an agent workflow,
or the owner with curl — works the queue through the API with a personal
access token (`soft-launch-auth.md`); if it is switched off, nothing in
the app changes.

`state ∈ new · triaged · approved · in_progress · on_dev · fixed ·
not_a_bug · duplicate`, plus `labels[]`, `external_ref` (the consumer's
issue / PR), `notes[]` (author, time, text — the TL;DR, "test this", a
reason; the app never interprets it), `history[]` (every state change,
who and when) and `ship` (set by approve). Transitions are the table in
`reports.TRANSITIONS`: `new → triaged | not_a_bug | duplicate`, `triaged
→ approved | new | closed`, `approved → in_progress`, `in_progress →
on_dev | fixed`, `on_dev → fixed | new`, anything closed `→ new`
(reopen). Nothing goes `new → fixed`. A disallowed move is `409`; each
allowed one is logged as `report.state`.

- `GET /api/reports?state=new` (owner-scoped; the consumer holds the
  owner's token) — oldest first, **full capture** per item (note,
  category, cards, step, seat, events window, pending decision,
  provenance, reporter display name) so one call is enough to decide.
- `PATCH /api/reports/{id} {state?, labels?, external_ref?}` · `POST
  /api/reports/{id}/notes {text}` — the consumer's side.
- `POST /api/reports/{id}/approve {ship}` — the owner's one action; the
  Health row has **Approve + ship** / **Approve** / **Not a bug** on
  `new` and `triaged` rows (and Reopen on closed ones), with the state,
  the latest note (the TL;DR) and labels inline, and the replay-at-step
  link.
- Reporter loop: `GET /api/reports/mine` feeds the lobby's **Account**
  sheet, which says where each report is in plain words
  (`Account.STATE_WORDS`) and shows the consumer's latest note; on
  `on_dev` it offers **It works** / **Still broken** → `POST
  /api/reports/{id}/verify {worked, note?}` → `fixed`, or back to `new`
  with the note attached. `on_dev` and `fixed` also email the reporter
  through the auth sender (Resend when configured; otherwise the notice
  is logged and listed under the owner's notices) with the "test this"
  note and a link to History.
- `FULLPOD_REPORT_WEBHOOK`: POST `{report_id, state, game_id}` on every
  state change, best effort; off by default — one owner polls.

**A reported game's directory is the reproduction** — the full stream
(every decision, to replay to the step) and `server_game_events.jsonl`
(the engine record a seed-based resume feeds, `save-resume.md`); the
report copies only a 50-event window and the decklists, not those (a
three-pilot game's are 20 MB + 13 MB). So `DELETE /api/games/{id}/history`
answers `409` while an open report points at the game
(`reports.open_report_games`); once it is closed the logs are the
reporter's to delete again. Evidence the consumer already has: the
`links` on the report, `GET /api/games/{id}/events`, the provenance, `GET /api/cards?name=`, `/api/status.version`
(is my fix on the box). What is not in the app, by design: triage,
diagnosis, branches, deploys — the consumer's own repo and guardrails
(budget per report, one run per transition, report text and events are
untrusted input, never touch `main`).

Not built from the TODO: a "fresh capture" on reopen (the reporter's
note is the capture; the game they re-tested has its own report), and
History rows showing state (the Account sheet is the list).

## Health panel (`Health.tsx`)

Top of Admin. Alerts → four cards (engine, warm pool, disk, server errors +
today's spend and cache rate) → running games table (● connected / ○
absent human seats, turn, age, quiet, waiting on, pilots, errors, $; stuck
rows in red) → last 14 days table + per-model row → games that went wrong
with Replay → problem reports → recent server errors (collapsed) → last
digest. Health refreshes every 10 s, metrics and reports every minute.

## Tests

`tests/test_health.py`: metrics from fixture streams and pilot logs (per
day, per model, anomalies, digest text); `game_row` and stuck detection
(quiet vs waiting-on-a-person); the ops loop flags a stuck game exactly
once and it shows in `/health` and `/alerts`; the structured log for a full
scripted game (`game.create` → `game.created` → `game.finished`, with
`game_id`); formatter shapes; alerts; reports live and from History,
visibility, owner-only routes.

## Known limits

- Latency is measured from the pilot's own log timestamps (LLM round trip
  only); there is no engine-side "decision requested → answered" clock for
  pilots.
- Cache hit rate per day uses the ledger's pilot rows; cache writes aren't
  broken out by the pilot, so they count as uncached input (same as the
  ledger).
- No paging. The digest and the banner are the alerting; a real pager can
  hang off `FULLPOD_SENTRY_DSN` or a future webhook.
- `metrics()` reads every game dir in the window on each call (cached per
  file, but the directory walk is O(games)); fine for hundreds of games a
  fortnight, revisit at thousands.
