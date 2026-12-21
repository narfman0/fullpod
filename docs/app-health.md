# App health — design (as built, 2026-09-17)

For the testing days: from a phone, in under 30 seconds, is the box
healthy, what is running, is anything stuck — and for every game that went
wrong, a trace afterwards. Server: `oplog.py` (structured log), `health.py`
(health / metrics / alerts / reports), the ops loop in `ops.py`; client:
`Health.tsx` at the top of Admin, the owner banner in the lobby, "Report"
on the board and in History.

Nothing here is a new source of truth. Everything is computed from what
already existed: the in-memory games, the persisted event streams, the
drivers' pilot counters, the usage ledger, the engine process.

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
| `pilot.llm_error` / `pilot.invalid` / `pilot.rejected` (WARN) | `pilot.py` | game_id, seat, n, message / option |
| `engine.ready` / `engine.exited` (ERROR) / `engine.restarted` / `engine.games_aborted` | engine + watchdog | pid, port, returncode, restarts |
| `engine.reader_failed` (ERROR) / `engine.reconnected` (WARN) | `SeatClient` | error, limit / reconnects (`game-runtime.md` "A reply the reader can't take") |
| `budget.refused` (WARN) | `_check_budget` | scope (global / credit / user_daily / user_monthly), user |
| `report.filed` (WARN) | `POST /api/reports` | game_id, user, report_id, note |
| `digest.sent` / `digest.skipped` | ops loop | date, sender / date (nothing broke) |
| `game.stored` / `game.store_failed` (WARN) | `GameArchive.upload` (`production.md` step 5) | game_id, gen, files, sent, bytes / error |
| `game.fetched` / `game.fetch_failed` (WARN) | `GameArchive.fetch`, a reader | game_id, files, bytes, ms / error |
| `games.pruned` | ops loop, hourly | cached, evicted, freed, kept_bytes |
| `store.dumped` / `store.dump_failed` (WARN) | ops loop, nightly | key, documents, logs, bytes / date, error |

The engine's own log is `$FULLPOD_HOME/engine/seat-host.log` (the JVM's
stdout and stderr); each game's record is in its game dir. A box's engine
log is read with `client.py engine-log` ("Reading the engine log" below).
Its WARN and above are also `engine.log` records on stdout (`engine_level`,
`line`; at INFO, so they count toward none of the app's WARN+ numbers), at
most 30 a minute and the rest one `engine.log_suppressed` (`engine.md`
"The engine's files"); `engine.card_db` is each boot's card DB copy and
`engine.ready` carries `boot_s`. On a crash and at park the boot's part
of the log goes to the bucket (`engine.log_uploaded`, or
`engine.log_upload_failed` and dropped; `engine.md` "The engine's files").

**The pilot log** is the other file per game: every LLM seat appends
`<game_dir>/<user>_llm.jsonl` as it plays (`pilot.PilotLog`) — a
`game_start` line naming the model, an `llm_response` (with `llm_ms`) or
`llm_error` per model call, and a `tool_call` per answered question carrying
the option, what the engine said about it, and both clocks. It is what
`health.pilot_stats` rolls up — once, when the game stops, into the
game's `game_stats` row the digest and Health read — and it is best effort: a log that can't be
written never stops a game.

`oplog.recent` keeps the last 50 WARN+ records in memory for the health
page; `errors_10m` counts them.

## `GET /api/admin/health` (owner)

`health.health()`:

- **engine**: `_status()`'s state plus `SeatEngine.info()` — pid,
  returncode, port, started_at, uptime, `restarts` (boots after the first),
  the heap ceiling, the engine pin, and the game counts (**Orphans** below).
- **disk**: `shutil.disk_usage` of the games dir; `low` under 1 GB.
- **games**: one row per game the registry holds (`game_row`): seat
  labels, which human seats have a socket, turn (last "— Turn N" message),
  age, last-event age, `waiting_on` (seats with a pending decision),
  `errors`, `usd` (ledger), pilot counters from the driver
  (`XMageGame.health()`: LLM calls / errors / invalid answers / gave-up per pilot seat, CPU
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

### Orphans

**Games alive on the engine against games the app knows.** The ops loop
`ping`s the seat host every tick over one connection kept for it
(`SeatEngine.ping`, `games_on_engine`); the app holds a row for every game
it started until it aborts or parks it, and ends the engine's game when the
driver stops. Anything the JVM still holds beyond that is a game nobody is
playing and nothing will free — the cold path, a table abandoned without the
driver getting there. The subtraction belongs to the tick that asked
(`SeatEngine.note_orphans`): both counts are read the moment the ping lands,
because a game leaves the registry before `shutdown()` reaches `end_game`
and counts taken apart show a ghost orphan after every Leave; and a
difference only counts once it has survived the next tick, which is long
enough for that shutdown to finish. That is `games`, `games_known` (what the
app holds right now) and `orphans` on the engine card, an owner alert ("N
games left on the engine that the app has let go of") when it is positive,
and the count on **`/api/status` as `games_on_engine`**, next to
`games_running` — where the Health heading reads what is live on a box, and
`client.py status --json` carries it through for a script that wants to
compare the two (the one-line reading keeps to the app's count). No answer
from the engine is no comparison, not zero orphans.

## `GET /api/admin/metrics?days=14` (owner)

`health.metrics()` walks `history.list_games()` over the `games` index
(`production.md` step 4) for the window and the pilots' logs
(`health.pilot_stats`, cached the same way), and rolls up by UTC day:

- games started / finished / aborted / interrupted (unfinished and not
  live: died with a server process) / stuck;
- **TTFD** median and p90 — "Table ready in Ns", created → first human
  decision (`summarize_game` now carries `ttfd`, `errors`, `llm_errors`,
  `stuck`; the lobby ignores them);
- LLM calls, errors and error rate; **invalid-action rate** — a
  `choose_action` tool call whose result carried `error` (the engine
  rejected the pilot's choice), per day and **per model** (`AGENTS.md`'s
  tracked metric; the model comes from the pilot log's `game_start`);
- two medians per day and per model: **latency**, the LLM round trip
  (`llm_ms` on an `llm_response` line), and **decision**, the whole question
  the engine waited for — `decision_ms`, from the question reaching the seat
  to the engine taking its answer, a routine answer with no model call in it
  included. A log written before these fields still reads: the gap between
  the previous line and an `llm_response` is the round trip, and it has no
  decision clock;
- $ and $ per game (ledger, by game_id);
- **anomalies**: the recent games that were interrupted, stuck, had LLM
  errors, took > 20 s to first decision, had other `error` events, had CPU
  thinks run to their cap 3 times or more, or a snapshot write over 5 s,
  with the reasons — linked to Replay from the Health panel.

### Engine perf (2026-09-22)

The XMage CPUs have a clock next to the pilots' now. `health.perf_stats`
reads a game's `engine.perf` events (`engine.md` "Perf records"; cached
per file like the pilot logs) and `perf_rollup` sums them: CPU thinks
(count, p50/p90/max ms, how many ran to their cap; `memos`, the passes
from the CPU's memo, counted apart and not timed), CPU windows (one CPU's
priority window with a think in it), table windows (all the CPUs'
thinking between two answers a person gave — what the window ceiling
bounds; p90 and max), snapshot writes (count, aborted, p50/max ms, max
MB) and the total time answers waited on the game lock, per seat too.
`by_model` gets an **`xmage-cpu`** row: calls are thinks (latency = think
ms), actions are CPU windows (decision = window ms), plus `timeouts`.
Every row now has `decision_p90_ms` too.

## Saturation: `GET /metrics` (2026-10-03, #57)

Health is a point in time and the owner metrics are finished games; "was
the box full at nine" needs a time series. `prom.py` serves the Prometheus
text format on a port of its own (`FULLPOD_METRICS_PORT`, 9091 in both Fly
configs, off when unset): Fly's `[metrics]` block scrapes it over the
private network into the managed Prometheus, Grafana is at
fly-metrics.net, and because the port is in no `[http_service]` the public
URL never serves it. The listener answers `/metrics` and 404s everything
else. No dependency — the format is a line a value.

Gauges, read from the live services at scrape time (one not known — no
engine, no answer yet — is left out, not written as zero):

| | |
|---|---|
| `fullpod_games_running`, `fullpod_games_max` | the box against its cap (`game-runtime.md` "A full box") |
| `fullpod_games_on_engine` | the engine's own count, as of the last ops ping ("Orphans") |
| `fullpod_games_stuck`, `fullpod_sockets_open` | flagged games; game websockets open |
| `fullpod_engine_up`, `fullpod_engine_restarts` | ready or not; restarts since the process started |
| `fullpod_engine_rss_bytes`, `fullpod_engine_heap_max_bytes` | the JVM's resident memory (`/proc/<pid>/status`) against its `-Xmx` |
| `fullpod_disk_free_bytes`, `fullpod_log_warnings_10m` | the volume; WARN+ records in the buffer's last ten minutes |

Counters, bumped at seams that already existed and held in the process (a
restart starts them at zero, which a Prometheus counter may do):

| | bumped by |
|---|---|
| `fullpod_games_started_total{how}`, `fullpod_games_refused_total{reason}` | `Services.require_room` — `new`/`resume`; `full`/`share`/`rate` |
| `fullpod_generations_refused_total{kind}` | `Services.require_generation_room` — a person's own `gameplan`/`strengthen`/`review` past the hourly count (`credits.md` "How often") |
| `fullpod_cpu_thinks_total`, `…_think_timeouts_total`, `…_think_seconds_total` | `cpu_think` perf records as they are drained ("Engine perf") |
| `fullpod_table_waits_total`, `fullpod_table_wait_seconds_total` | `table_window` records: how long a human waited on the CPU seats |
| `fullpod_snapshot_seconds_total` | `snapshot` records |
| `fullpod_llm_calls_total{kind}`, `fullpod_llm_usd_total{kind}` | `UsageLedger.record` |

The two to watch for a full box: `games_running / games_max`, and
`rate(cpu_think_timeouts_total) / rate(cpu_thinks_total)` — thinks running
to their cap is what CPU starvation looks like before anyone reports it.

Known limits: the heap *in use* is not here — only the JVM knows it, and
reporting it is an engine change; RSS against the ceiling is the proxy
(`engine.md` "Numbers": RSS runs to the ceiling + ~0.6 GB under load).
Labels are low-cardinality on purpose: nothing per game or per person.
Not yet seen scraped on a box — the first promotion that carries it is
the check.

## Watchdog and ops loop

`ops.ops_loop` runs every `FULLPOD_OPS_INTERVAL_S` (5 s) for the life of the
app, each step guarded so one failure can't stop the others. Two of the
steps read Postgres, which bills what leaves it (Neon's free plan: about
5 GB a month), so they do not run every tick: idle tables are swept once a
minute (`TABLE_SWEEP_INTERVAL_S`), and the bucket's retry reads the games
index only when a row changed since it last found nothing to do, or every
ten minutes (`BACKUP_RECHECK_S`; `GamesIndex.version`):

1. **Engine watchdog**: `SeatEngine.exited` (started once, JVM gone) →
   `engine.exited`, every game is parked (`GameRegistry.engine_crashed`,
   `engine.games_parked`): their players lived in the dead JVM, but the
   game isn't over, so each hears "The game engine crashed and is
   restarting — nobody won; the game is paused where it stopped. Resume
   it from the lobby." and is paused like a promotion parks it (no
   `game.finished`, the saved board kept), or ends with the reason when
   it could never be resumed; then `server.start()` again (`restarts` +=
   1), with exponential backoff on failure (10 s · 2ⁿ, capped at 5 min).
   The JVM runs with `-XX:+ExitOnOutOfMemoryError`, so a heap that runs
   out is an exit the watchdog sees, not a JVM that plays on with dead
   threads and a card DB that can't query (2026-09-24).
2. **Stuck detector** (above).
3. **Daily digest**: after `FULLPOD_DIGEST_HOUR` UTC (default 8; empty
   disables), once per date (recorded in the document store, so restarts
   don't resend): the two most recent days of `metrics()` plus spend,
   whatever `alerts()` says is wrong right now (the digest and the banner
   are the alerting, so a condition only Admin would show — orphaned engine
   games — is in it) and the anomalies, sent through the magic-link sender —
   Resend when configured
   (`Sender.notify`), else logged and kept on the Admin page (`PasteSender`
   notices). The last line is `Credit outstanding: $x.xx` — what we owe
   people, next to what we spent (`docs/credits.md`).

   **Only when something broke** (owner decision, 2026-10-10: a mail every
   quiet morning trained the owner to ignore it). `health.digest_news`
   decides: the digest goes out when an error-level alert is up (every day
   it stays up), when a warning is up that the last digest sent didn't
   carry (same key and text, so a count that moves counts as new), or when
   a game in the two-day window has anomalies no earlier digest named. A
   day with none of those is still marked done and logs `digest.skipped`;
   its numbers stay on Admin Health. The `ops/digest` document keeps the
   game ids already named (the last 500) and the warnings up at the last
   check, so one that clears and comes back is news again.

### Sentry

`FULLPOD_SENTRY_DSN` (a Fly secret) initialises `sentry_sdk`, a dependency
since 2026-10-04 — before that the image never had it and the variable did
nothing. Unhandled exceptions in a request go there, and so does every
`logger.error` / `logger.exception` (the SDK's logging integration), which
is where the server's own caught failures already speak. Each event
carries the build's commit as its release and the box's host
(`FULLPOD_PUBLIC_URL`) as its environment. No tracing; `send_default_pii`
is left off, so no cookies, addresses or request bodies. Unset, nothing is
initialised. Not yet seen on a box: no project exists and no box has the
secret.

## Owner alerts

`health.alerts()` → `GET /api/admin/alerts` (also inside `/health`). The
lobby polls it every 30 s for the owner and shows the pills at the bottom
(tap → Admin): engine down; engine restarted since boot; N games stuck;
pool starved; disk under 1 GB; daily budget ≥ 80% / reached; ≥ 5 server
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
reproduction needs) and `perf` (`report_perf`, 2026-09-22: the game's
last 100 perf records up to the step, their rollup and the last
`engine.busy`, so a "the game is slow" report carries which seat thought
for how long and what the snapshot cost; `engine.perf` / `engine.busy` stay
out of the 50-event window). No game → an idea with none of that. Only a
participant (or the owner) may report a game — live or recorded, public
or not: a public game's replay is anyone's, its capture is not (#112).
A `game_id` that is not a game id (`archive.valid_id`) is `404` before
anything reads the disk. Each report stores up to a few hundred KB of
capture and lands in the owner's queue, so one account files at most
`REPORTS_PER_HOUR` (10) an hour — the store-backed limiter the sign-in
routes use — and holds at most `OPEN_REPORTS_MAX` (20) open; past either
it is `429` and nothing is stored. The owner is not limited (#126).

The capture is stored whole, unredacted: it is what reproduces the
problem, and it reads past the reporter's seat — every seat's board with
its hand, the pending decisions, the seed and every `.dck`. So it is the
owner's alone: `GET /api/reports/{id}` gives the reporter their record
with `events`, `pending` and `provenance` emptied and no `perf`
(`routes/reports.py` `reporter_view`); the owner's read, the queue and
the Admin page's report view carry all of it.

**Stored in the document store** (`reports.py` `ReportStore`, 2026-10-05,
#69), apart from the game, so a report **outlives the game's logs** and
the volume: on whatever `FULLPOD_DB_URL` names, any machine reads it. A
report is two documents under its id:

- the **record**, in `reports` — everything above but the payloads, plus
  `event_count`, the lifecycle (below) and `links`, which still point at
  the game (its replay, its stream, its directory);
- the **capture**, in `report_captures` — `events`, `pending`,
  `provenance`, `perf`, `console`.

Why two: the capture is almost all of a report's weight. The events
window carried whole boards (since #76 only each seat's first board in it
is whole, the rest deltas), so on `fullpod-dev` (36 reports, measured
2026-10-05) the captures are 8.9 MB — 0.22 MB median, 0.78 MB the
largest — and the records 82 KB, 2.3 KB each. Every list (the Admin
rows, a person's own reports behind the Account sheet and the History
badges) and every lifecycle write needs only the record, so it reads and
writes 2 KB, not half a megabyte; only one report's read and the queue
(which hands a consumer the full capture on purpose) fetch captures. The
capture stays a document rather than a file because it is the
reproduction — a file would leave the one part that matters on the
volume this step takes reports off.

Every query reads by field (the store's filtered `list`): the lists by
`state` (open = `new` or `in_progress`) and by `user_id`, the open
reports by `game_id` — a reported game's directory is the reproduction,
so `DELETE /api/games/{id}/history` is refused while an open report
points at it (a closed one no longer holds it). `ReportStore.sweep`
deletes *closed* reports, record and capture, `FULLPOD_REPORT_KEEP_DAYS`
(90; 0 = keep) after their last change, from the ops loop once a day;
open reports stay, and a record with no lifecycle at all counts as
closed by age since filing.

Reports used to be files — `games/reports/<id>.json`, and before
2026-09-16 `games/<game>/reports/<id>.json`. Boot imports both layouts
once (`import_legacy_files`, beside the other stores' legacy imports in
`app.py`): per id, so an interrupted import resumes and the root's copy
of a report wins over a per-game one; normalized on the way in (today's
three states, the legacy `user` email turned into `reporter` and
dropped), so queries can filter on the stored fields; then a marker
(`ops/reports_imported`), so it never runs again — not even once the
sweep has emptied the collection, which would otherwise bring swept
reports back from their files. The files are kept and nothing reads
them. The record carries `user_id` and a `reporter` display name —
never an email. `GET /api/admin/reports` (newest first, without the
capture), `GET /api/admin/reports/{id}` (everything; the old
`/{game_id}/{id}` address still opens a report about that game).

**Replay at step**: `#replay/<game_id>?at=<event_seq>&pov=<seat>` opens
the replay scrubbed to the last board at or before that event, from the
reporter's seat — `App.tsx` routes the hash, `Replay` jumps once when the
stream arrives. The Health panel's report rows show the category, the
step (turn · phase · decision kind), expected, cards, and that link; the
"Trace" toggle shows the pending decision, console, provenance and
events inline.

## The report queue (2026-09-16)

The seam (TODO "Feedback queue", decision: decouple): the app keeps a
status it never drives. A consumer outside the app — an agent workflow,
or the owner with curl — works the queue through the API with a personal
access token (`soft-launch-auth.md`); if it is switched off, nothing in
the app changes.

**Status is a dropdown** (user decision 2026-09-16: "a combo box — no
status, in progress, closed"): `state ∈ new · in_progress · closed`. Any
change is allowed. **Closed is done for ever**: it leaves the Admin list,
the reporter's list and the queue (`GET /api/reports?state=closed` still
answers on purpose), and the sweep deletes it `FULLPOD_REPORT_KEEP_DAYS`
after its last change. The first lifecycle's eight states are read as
these three (`triaged` → no status; `approved` / `on_dev` → in progress;
`fixed` / `not_a_bug` / `duplicate` → closed). Records are read through
one place, `reports._normalize` (also what the import stores), which
defaults every field a later form added (category, expected, cards, step, client, pending, provenance,
console, and the lifecycle fields): the response models require them,
and one old record short of a field was a 500 for the whole list
(2026-09-17, report `89e175786e`). The record also carries
`labels[]`, `external_ref`, `history[]` (every change, who and when,
logged as `report.state`) and **`notes[]` — "what was done"**: the
consumer's TL;DR, the owner's own line, anything; the app never
interprets it.

- Admin Health row: the report **as filed** (note, expected, category,
  cards, step, replay-at-step link) — never edited — then a "What was
  done" section listing the notes with a line to add one, and the status
  dropdown on the right.
- `GET /api/reports?state=new` (owner-scoped; the consumer holds the
  owner's token) — oldest first, **full capture** per item so one call is
  enough to decide. `PATCH /api/reports/{id} {state?, labels?,
  external_ref?}` · `POST /api/reports/{id}/notes {text}`.
- Reporter loop: `GET /api/reports/mine` feeds the lobby's **Account**
  sheet — each open report with its status in plain words and the notes;
  the same rows also say where a report got to on the **History row** of the
  game it is about: a badge ("reported", "reported · in progress") whose
  title carries the newest note and which opens the Account sheet, the list.
  A closed report is done for ever and leaves that list, so it leaves the
  row with it. The owner closing a report emails the reporter what was done
  (Resend when configured, else the notice is logged and listed for the
  owner) once per report — a reopen and a second close stay quiet — unless
  they turned that off — `report_emails` on the user document, absent =
  on, `POST /api/me/report-emails {enabled}`, one button under "Your
  reports" in the sheet; the email itself says so. The notes reach the
  sheet either way, and the webhook never depends on it. `POST
  /api/reports/{id}/verify {worked, note?}` lets a reporter close one or
  send it back to no status with a reason (an API for the consumer's
  "test this"; the sheet doesn't surface it today). It is taken only when
  it moves a report the owner has moved (409 on a `new` one, or one already
  where the answer puts it), so each answer needs an owner move first, and
  it never mails anyone: a reporter alone could once flip a report closed
  and back without limit, each close an email past the day's cap (#121).
- `FULLPOD_REPORT_WEBHOOK`: POST `{report_id, state, game_id}` on every
  state change, best effort; off by default — one owner polls.

Evidence the consumer already has: the `links` on the report, `GET
/api/games/{id}/events`, the provenance, `GET /api/cards?name=`,
`/api/status.version` (is my fix on the box). What is not in the app, by
design: triage, diagnosis, branches, deploys — the consumer's own repo
and guardrails (budget per report, one run per transition, report text
and events are untrusted input, never touch `main`).

### Working it (2026-09-18)

The consumer is `python -m fullpod_server.client --base <box> reports …`
(sign-in as for every other verb: `--token` / `FULLPOD_TOKEN` or the local
owner cookie), never a
hand-rolled `curl` (AGENTS.md: maintenance is CLI tools). Output is one
line per item; the note text is a template constant in `client.py`,
tested in `tests/test_client_reports.py`:

- `list [--state new|in_progress|closed] [--json]` — oldest first,
  `id  state  category  reporter  "note"`, then `— <first line of the
  latest note>` when the report has one (a `Triaged …` marker shows
  there; `--json` rows carry it as `latest_note`).
- `show <id> [--out FILE]` — the full capture as JSON (an agent Reads
  the file; the events window is long).
- `take <id> --issue N [--label …]` — in progress, the category as a
  label, note `Taking this as: <the issue's title>. (<its URL>)`. The
  CLI reads the title and the URL from `gh` itself, so a caller composes
  no part of the note.
- `done <id> --sha <sha> --what "…"` — `external_ref` = sha, label
  `fixed-on-main`, note `Done on main in <sha>: <what>. Reaches <host>
  with the next deploy.`
- `close <id> [--what "…"] [--verified]` — closed (the reporter's email
  carries every note). Refused while a recorded sha is not on the box —
  the box reports the promotion's HEAD, so the fix must be that commit
  or an ancestor of it, which the checkout the CLI runs from answers
  (`git merge-base --is-ancestor`, fetching once if it has not seen the
  box's commit; no checkout = no answer = refused) — unless `--verified`
  (the reporter confirmed); with no sha recorded — nothing was done —
  `--what` is required, so the reporter always reads why.
- `note <id> "…"` — a free note.

The same CLI answers "what is live on that box" — `status [--json]
[--wait-quiet SECONDS]`, one line: engine state, games running, build sha,
engine pin, the card index's snapshot date (flagged over 30 days old, as the
Health heading flags it) and the public feature flags. `/api/status` is
public, so `status` is the one verb that signs in with nothing, and `--json`
answers in a flat shape (`engine_pin`, not `version.engine_pin`) so a caller
doesn't track where the route keeps a field. Exit codes are the reading a
script wants: 0 read it, 3 the box did not answer, and with `--wait-quiet`
0 the box is quiet / 1 games are still running at the deadline. With
`--wait-quiet` every read is a poll, the first included: a miss is a blip
on a busy box and is asked again, and 3 means no poll answered before the
deadline. A miss always names its cause — the exception's type
(`ReadTimeout`) when its text is empty. CD is its
other consumer (`docs/deploy-fly.md` §10); templates and exit codes are
tested in `tests/test_client_status.py`.

Who runs it and when is the `next` skill (`.agents/skills/next`): the
owner asks what's next, the skill lists the open issues and `reports
list` on each box, and a report becomes an issue only when the owner
picks it. One thing does run on its own — the daily triage below. Until
2026-09-30 it only ever filed issues and wrote notes; now it also fixes
what is in its lane ("Fixing it" below).

### Reading the engine log (2026-10-01)

`python -m fullpod_server.client --base <box> engine-log [--lines N]`
(owner sign-in, as above) prints one header line — `# <host>: <path>,
<size> bytes, modified <UTC time>; last <n> line(s)`, with ` (more
above)` when the log goes on further back — then the log's last lines
as they are. It reads `GET /api/admin/engine-log` (`api.md` "Owner
admin"), which serves a bounded tail: at most 2000 lines, taken from at
most the last 512 KiB of the file, because the log is appended to for
the life of the volume. A box with no log yet (the engine never started
there) prints `# <host>: no engine log at <path>` and exits 1. This is
where an out-of-heap or a CPU "thinks too long" line is found
(`engine.md` "What a think holds"), with no `fly ssh` session. A line
older than the window is still only on the volume — the known limit; a
tail is what an investigation has needed so far.
Template and bounds are tested in `tests/test_client_engine_log.py`.

### Being told (2026-09-26)

A scheduled agent cannot reach the owner through the thing it produces.
The daily triage routine (a cloud Claude Code routine, 11:00 UTC, model
Opus 5.5 since 2026-12-20, Fable before) used to open a pull request with the owner's own GitHub token, and
GitHub notifies nobody of their own action — the owner is also the
repository's only subscriber, so three triage PRs came and went unseen.
(Since 2026-09-29 it files an issue and opens no PR at all —
`multi-agent.md` "The backlog is GitHub issues" — which removes the
merge, not the need to be told: GitHub says nothing about your own
issue either.)
It signs in to fullpod-dev with `FULLPOD_TOKEN`, a token of its own
(label "triage routine") set in the routine's cloud environment: until
2026-12-04 it used `--email "$FULLPOD_OWNER_EMAIL"`, and once fullpod-dev
turned `open_signin` off every sign-in failed, the failure notice
included, so two mornings of reports went untriaged and unannounced.
The queue's own mail does not cover it either: `reports close` emails the
*reporter*, and a triage that takes a report or writes a note sends
nothing to anyone.

So a notice is a verb, like everything else a script does to a box:

- `notify "<subject>" --text "<body>"` (`--text -` reads the body from
  stdin, which is how an agent sends more than one line) — POSTs the
  owner-only `/api/admin/notice` and prints
  `<host>: notice to <to> via <sender> — <subject>`. The mail subject is
  the template `Full Pod: <subject>`, squashed to one line, so the
  owner's inbox sorts these without opening them; the body is the
  caller's words. Both halves are required, refused by the CLI before the
  request and by the route on its own.

The route addresses the notice and nothing more: `FULLPOD_OWNER_EMAIL` is
the recipient, and `Sender.notify` delivers it — through Resend where
`RESEND_API_KEY` is set (fullpod-dev), and otherwise to the log and the
Admin page's notices, exactly as a magic link degrades, so a caller never
has to ask which box it is talking to. Tested in
`tests/test_client_notify.py` (the paste sender records what Resend would
have been handed).

What the triage sends, and when: since 2026-12-04, only a notice that it
could not do its job (the box unreachable, a sign-in that failed, `gh`
missing, a capture it could not fetch). Feedback it triaged is not news
for the owner any more: each issue it files is labelled `agent` and
worked, and what needs a person reaches them as `ship.yml`'s one email
(`multi-agent.md` "Shipping"). Silence is the common case.

### Fixing it (2026-09-30, the agent workflow since 2026-12-04)

The owner's wish on 2026-09-30 was a fix whenever a report comes in. The
2026-09-29 decision had the run stop at the issue, so nothing moved
until the owner assigned it — three triaged issues sat a day. The
2026-09-30 answer was for the triage to fix server-lane issues itself,
which its prompt never carried out. Since 2026-12-04 the triage labels
every issue it files `agent`, and `.github/workflows/agent.yml` fixes
it — both lanes, engine issues one at a time — with a second agent
reviewing before anything lands on `main` (`multi-agent.md` "The agent
workflow"). The issue's comments say what landed or why it waits on the
owner; `reports done` stays with the promotion that ships the fix.

The notice travels through the box, so a box that is *fully* down cannot
send its own alarm — the run has nowhere to post and fails instead, and
silence then reads the same as a quiet queue. Nothing pushes a box-down
alert today: `alerts` above is polled by the owner's own lobby, and
`status` is what CD and a person run against a box they already suspect.
That is the known limit of this channel; an alarm that does not depend on
the box being up is its own task.

Which feedback is *new* is the report's own record, not a memory of what
ran yesterday. A verdict the triage reaches without taking a report — a
rules question the engine got right, a duplicate, noise — goes on as a
note beginning `Triaged <date>:`, and a report whose `latest_note`
(carried by every `list` row) starts with `Triaged` is skipped by every
later run. Without that marker the same three not-a-defect reports were
re-diagnosed every morning: they stay in state `new`, because closing one
is the owner's call and the triage never closes anything, so the state
alone could not say they had been read. A known limit: the owner is the
only one who can end that loop, by closing the report with the line the
notice handed them.

## Health panel (`Health.tsx`)

Top of Admin. Alerts → cards (engine, with what it holds against what the
app knows; disk; server errors + today's spend by provider) → running
games table (● connected / ○ absent human seats, turn, age, quiet, waiting on, pilots, errors, $; stuck
rows in red) → last 14 days table + per-model row → games that went wrong
with Replay → problem reports → recent server errors (collapsed) → last
digest. Health refreshes every 10 s, metrics and reports every minute.

## Tests

`tests/test_health.py`: metrics from fixture streams and pilot logs (per
day, per model, both latencies, anomalies, digest text); `game_row` and
stuck detection (quiet vs waiting-on-a-person); the engine's game count
against the app's, the orphan alert and its digest line, the paired counts
and the second tick that keeps Leave from raising a ghost, `games_on_engine`
on `/api/status`, and `SeatEngine.ping` over a stubbed socket (a count, a
dead socket dropped, the next tick reconnecting); the ops loop flags a stuck
game exactly once and it shows in `/health` and `/alerts`; the structured log for a full
scripted game (`game.create` → `game.created` → `game.finished`, with
`game_id`); formatter shapes; alerts; reports live and from History,
visibility, owner-only routes; the report store — both file layouts
imported once, record and capture apart, the reads by state, reporter
and game, the sweep (`tests/test_health.py`; `ReportStore` is plain
`DocumentStore` calls, which `test_storage.py` runs on Postgres too). `tests/test_pilot.py` covers the log a pilot
writes: both clocks on an answered decision, no `llm_ms` on a routine one,
and a rejected answer landing in the invalid-action rate.

## Known limits

- Both latencies are the pilot's own clocks. `decision_ms` starts where the
  engine's question reaches the seat, so the socket hop and whatever the
  engine spent before parking the question are outside it. The JVM's own
  clocks are the perf records, which time the CPU seats and the snapshot,
  not a pilot's question.
- A CPU think's `nodes` is a JVM-wide counter (every game's thinks share
  it), and its clock starts when the think is submitted to the shared
  simulation pool, so on a box running several games a think can spend its
  cap queued.
- No cache-hit rate, per day or rolling (dropped 2026-09-20; it was noise
  at Haiku scale and its alert a false alarm — `cost-and-usage.md`).
- A report's read-modify-write (a note, a label, a state) holds a lock
  in one process. Two processes changing the same report at once — only
  possible with more than one front (stage 2, `production.md`) — can
  lose one of the two changes; the store has no compare-and-set yet.
- No paging. The digest and the banner are the alerting; a real pager can
  hang off `FULLPOD_SENTRY_DSN` or a future webhook.
- Orphans are a count, not a list: the engine's `ping` says how many games
  it holds, not which, so nothing can name or free one — a restart does.
- `metrics()` reads every game dir in the window on each call (cached per
  file, but the directory walk is O(games)); fine for hundreds of games a
  fortnight, revisit at thousands.
