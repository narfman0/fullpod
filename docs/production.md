# Production: the volume becomes scratch, then a front tier and game hosts — design (2026-10-04)

What `fullpod` (prod) is, what has to exist before it takes users, and how
it becomes more than one machine. `deploy-fly.md` is how the image and the
dev box are built and promoted; this is what is different about a host
other people depend on. Nothing here is deployed: "no prod deploy yet"
(`AGENTS.md`) holds until the owner lifts it, and the `fullpod` app does
not exist on Fly.

Every section says which of its parts are **built** and which are
**designed, not built**. The work that is left is the next section; there
is no umbrella issue (the last, #63, was closed when prod was deferred),
and a line of it becomes an issue when it is handed out.

## Remaining work (prod deferred, owner decision 2026-10-23)

Prod is deferred: nothing here is scheduled, and "no prod deploy yet"
(`AGENTS.md`) holds. What is left, in order, each line pointing at the
section that designs it. The decisions that gate it are at the end of this
document ("Decisions the owner has to make"); the first of them lifts the
deferral.

**Stage 1: one box, before it takes users**

- [ ] The `fullpod` app, its database, bucket and secrets (needs the
  owner; "The deploy path").
- [ ] `deploy-prod.yml` on `deploy/prod`: only a SHA already on
  `deploy/dev`, its own scoped token, its own smoke accounts ("The deploy
  path").
- [ ] An outside check of `/healthz` that reaches the owner, and the
  saturation conditions as notices from the ops loop ("Being told the box
  is unwell").
- [ ] `next` and the triage run read prod's report queue.

**Stage 2: a front tier and game hosts** (order steps 7–12, "Order")

- [ ] The limiter and the per-person counts in the store; `NOTIFY` for
  tables.
- [ ] `FULLPOD_ROLE`, the host's heartbeat, placement, and the front's
  proxy and signed header, first as two processes on one box.
- [ ] The cap in CPU seats, re-measured.
- [ ] One front and one game host on `fullpod-dev`.
- [ ] The drain and the deploy workflow that drives it.
- [ ] More hosts, by hand; starting them automatically later. A second
  game host waits until one larger host is not enough ("When").

## Principles (owner decisions, 2026-10-04)

- **Least coupled to a cloud provider.** Fly is today's host; GCP is the
  preferred destination if its costs allow, and AWS is not ruled out. So
  everything the product depends on is something every provider sells
  the same way: **containers**, **Postgres**, **an S3-compatible object
  API** and **a private network between machines with one public HTTPS
  entry**. Routing, placement and draining are our code over Postgres,
  never a provider feature — no `fly-replay`, no load-balancer rules per
  machine, no service mesh.
- **Postgres first.** Before anything else in this document, the document
  store runs on Postgres. It is the one piece every later step and every
  provider shares.
- **Split along state, not along language.** More than one machine means
  a stateless **front tier** and stateful **game hosts** (stage 2), not a
  pool of web servers beside a pool of JVMs ("Rejected" below).

## No volume (what `fullpod-dev`'s held, measured 2026-10-04)

| what | size | where it goes |
|---|---|---|
| `fullpod.sqlite3` — users, sessions, links, tokens, decks, AI decks, gameplans, reviews, strengthen, tables, follows, flags, `ops`; the `usage` and `credits` logs (and `access_requests`, unread since sign-up opened) (`storage.py`) | 0.8 MB | Postgres (step 1) |
| `games/<id>/` — `events.jsonl` (the stream: history, replay, share, review), the engine record `server_game_events.jsonl`, the seats' `.dck` files, `snapshot.bin` (the saved board a resume loads) | **636 MB, 225 games**; the largest three 39–54 MB, almost all of it `events.jsonl` | the bucket, zstd per file (step 5, built: every stopped game is uploaded, and this directory is a cache of it pruned by age and size; on `fullpod-dev` the backfill of the games from before is pending); a row in the `games` index (step 4, built: history, Spectate, the per-person counts, Health and the digest read it, not these directories); a park uploads the game inside its bound, a running game is checkpointed every turn, and a resume fetches a game that is not here (step 6, built) |
| `games/reports/*.json` (and the older `games/<id>/reports/`) | 36 reports, 9 MB | the `reports` and `report_captures` collections (step 3, built; the files are imported once and then unread) |
| `secret` — the cookie/token HMAC key, generated when `FULLPOD_SECRET` is unset | 4 KB | a provider secret (step 2) |
| `engine/seat-host.log` | 2 MB | stays, appended across boots; its WARN+ lines also go to stdout (`fly logs`) since #81, and each boot's part goes to the bucket as `engine/logs/<boot-ts>.log.zst` on an engine crash and at park |
| `engine/seat/db` (card DB), `classpath/` | 50 MB | derived: copied from the image on every boot since #81, so the volume's copy is never read twice (`engine.md` "The engine's files") |
| `engine/warm`, `engine/xmage-server.log`, `engine/xvfb.log`, `engine/server_config.xml` | 9 MB | nothing: left by the five-JVM engine replaced 2026-09-16, which nothing reads; the boot sweep removes them (`sweep.py` `sweep_leftovers`) |

Card data, the engine and the golden decks are in the image, not on the
volume.

**`fullpod-dev` runs without it since 2026-10-06** (#82, a day after the
bucket went live rather than the week first planned). What it held then: the
34 most recent games (143 MB), every one also in the bucket (264 stored, the
index's 264 rows agreeing); the 36 report files, all in the store; the card
DB and classpath files, rewritten from the image every boot; and
`engine/seat-host.log` (3.4 MB), whose lines from before #81 were nowhere
else and were copied off first. A snapshot was taken, then the machine was
destroyed — Fly does not drop a mount on a deploy ("has a volume mounted but
app config does not specify a volume") — and the deploy made a new one with no
volume. The owner checked play on it (deploys and restarts in the middle of
a game, old replays, share links, reports, deleting history) and destroyed
`fullpod_data` on 2026-10-08; its snapshots, which flyctl cannot delete, lapse
by their 5-day retention.

## The volume becomes scratch (in progress: each step says what is built)

Six steps, in order. Each is worth having on today's one box, none changes
what a player sees, and after the sixth the disk holds only running games
and derived data. This is the first half of stage 1 *and* of stage 2:
the backup that stage 1 needs and the shared state that stage 2 needs
are the same work.

1. **Postgres is the document store.** Built, and `fullpod-dev` runs on
   it ([#67](https://github.com/narfman0/fullpod/issues/67)).
   `PostgresStore` implements the whole `DocumentStore` protocol on two
   tables (`documents` as JSONB by `(collection, id)`, with a GIN index on
   the body; `logs` by sequence), and the image installs the driver and
   its pool (`--extra postgres`), so every collection above moves by
   setting `FULLPOD_DB_URL`. What makes it more than a second
   implementation:
   - **CI runs it.** The server job has a `postgres:18` service container
     (the major version `fullpod-dev`'s Neon project runs) and sets
     `FULLPOD_TEST_PG_URL`, so `test_storage.py` runs the
     conformance tests, the retry tests and the copy's round trip on
     Postgres as well as sqlite on every push.
   - **A pool, and one retry on a dropped connection.** Every thread
     shares a `psycopg_pool` pool (at most ten connections; one held
     open). A call whose connection the database dropped — a Neon
     suspend, a provider's maintenance restart — has the pool check its
     idle connections and runs once more; a second failure, or a query
     error on a live connection, is the caller's. The pool closes a
     connection idle for four minutes, under Neon's five, so the retry
     is rare. Known limit: a connection that breaks after an `append`
     reached the server but before its reply appends that row twice.
   - **Filtered reads.** `list(collection, where=…)` and `rows(log,
     where=…)` return only what matches, on both backends: field
     equality, a dot into a nested object (`{"patreon.id": …}`), a tuple
     meaning "any of" (`{"status": ("open", "starting")}`), a field
     holding an array matching when it holds the value (`{"people":
     user_id}`, step 4), every key ANDed; nothing richer — no "not
     equal", no range, no null (the `storage.py` docstring). Every caller that read a whole collection
     to keep a few rows reads by it now: a table by code, by game and by
     status; a user by email and by Patreon id; a person's tokens,
     follows, reviews, strengthen reports, credits rows and usage
     summary; a non-owner's decks; the problem reports by state, by
     reporter and by game (step 3). What still reads everything wants
     everything: the admin's user list and name search, the usage
     summaries, the AI-deck registry, the owner's decks (the ones with no
     `user_id` are the owner's, which equality cannot ask for).
   - **`python -m fullpod_server.dbtool copy --to <url> [--from HOME]`**
     copies a sqlite home's store into an empty Postgres database in one
     transaction — documents with their `updated` stamps, log rows in
     order — refuses a database that already has rows, and reads the
     counts back; its test is a round trip. `dbtool latency [--url]
     [--user]` times what every authenticated request asks of the store.
   - **What a request costs** (`dbtool latency`, 2026-10-05, a copy of a
     dev home — 129 documents, 1,457 log rows — on this machine; Postgres
     16 in a local podman container, so loopback, no network): an
     authenticated call reads the user's row **once**: the session
     middleware reads it, `touch` stamps that same row, and the route's
     `Ident` (and `/api/me`) take it from `request.state` (#77; it was
     four reads — the middleware and the route each resolved the person,
     and `touch` read the row again each time). That one read is **0.01
     ms on sqlite and 0.11 ms on Postgres** (p50; p95 0.01 / 0.13 ms;
     two reads measured 0.22 ms before #77). A bearer token adds one read
     of the token. Opening the store is 54 ms on Postgres (the schema,
     then the pool's first connection).
     `test_one_read_of_the_person_per_request` keeps the count at one.
   - **On Neon** (`dbtool latency` on `fullpod-dev`, 2026-10-06, the box
     in Fly `iad` and the database in AWS us-east-1, direct endpoint):
     that one read is **3.0 ms p50, 3.7 ms p95, 9.6 ms worst**; opening
     the store is 149 ms, once per boot. Four reads, as before #77, would
     have been about 12 ms on every request. The first request after
     Neon has suspended (five idle minutes, the free plan's fixed
     setting) is not measured yet: the box itself idle-stops, so that
     cold start mostly lands on a boot that is already paying the JVM's.

   **`fullpod-dev` runs on it** since 2026-10-06: Neon project
   `falling-lab-64749331`, branch `production`, database `neondb`,
   Postgres 18 (CI's service container is the same major). The switch:
   `FULLPOD_SECRET` set first (step 2), the code promoted so the reports
   and the games index were already in the store, then `dbtool copy
   --from /data` on the box into the empty database and `FULLPOD_DB_URL`
   set from `neon connection-string` (the direct endpoint — the store has
   its own pool), neither printed. The owner had `/data/fullpod.sqlite3`
   deleted the same day, so there is no way back to SQLite on that box:
   unsetting `FULLPOD_DB_URL` would boot it on a new, empty store. The
   week of play planned before calling it done was cut short: the owner
   judged it tested enough on 2026-10-06, the day of the switch. Besides the provider's own backups (Neon's
   point-in-time restore), the ops loop dumps both tables to the bucket
   nightly (step 5, "The nightly store dump"), a copy that does not depend
   on that provider.
2. **`FULLPOD_SECRET` is a provider secret.** Generated into the volume it
   is one more thing a restore has to carry, and a restore without it
   signs everyone out and voids every access token; stage 2's machines
   must share it anyway. Built: a box whose `FULLPOD_DB_URL` is a network
   store (anything but `sqlite:///`) and has no `FULLPOD_SECRET` refuses
   to start rather than generate one (`auth.secret`, checked in
   `create_app`); on SQLite the generated file stays, since it shares the
   accounts' disk. On `fullpod-dev`, `FULLPOD_SECRET` is a Fly secret
   holding the `/data/secret` value it had generated (set 2026-10-05,
   read on the box and fed to `fly secrets import`, never printed), so
   nobody was signed out. The file is unread while the variable is set,
   and the boot sweep removes it then (`sweep.py` `sweep_secret`, #81);
   without the variable it is the key and stays.
3. **Reports are a collection.** Built
   ([#69](https://github.com/narfman0/fullpod/issues/69); `app-health.md`
   "Report a problem"). A report is a record in `reports` and its capture
   — the events window, pending decision, provenance, perf, console — in
   `report_captures`, both by its id: on `fullpod-dev` the captures are
   8.9 MB of the 9 MB (the window's events carry whole boards), and every
   list and lifecycle write needs only the 2 KB record. Every read is by
   field — state, reporter, game. `games/reports/*.json` and the older
   `games/<id>/reports/*.json` are imported once at boot, beside the
   other stores' legacy files, normalized and then marked done so the
   sweep emptying the collection never brings them back; the files are
   kept and nothing reads them. A report's `links` still point at its
   game, which a report filed from History fetches from the bucket when
   it is not on the box (step 5). `client.py reports …` is
   unchanged, its tests too.
4. **A `games` index.** Built ([#70](https://github.com/narfman0/fullpod/issues/70);
   `games_index.py`). One document per game in the `games` collection:
   `game_id`; `state` — `finished` once the stream says so, else
   `running` while a session holds it, else `parked`; `owner`;
   `people`, the creator and every seated person as a list, so "a
   person's games" is `where={"people": user_id}` (a field holding an
   array matches when it holds the value — the one thing `where` gained
   for this, on both backends); `visibility`; `engine_pin`; `started`;
   `touched`, when the row was last written, which is the listing's
   order; `host`, stage 2's, None on one box; and `summary`, exactly
   what `history.summarize_game` computes from `events.jsonl`.
   - **Written** by the registry: a stub at create (owner, seats'
     people, visibility — before the driver records anything) and the
     state at a resume, both before anything is awaited, so the
     per-person counts see the game at once; then a rewrite from the
     stream on each lifecycle event (`game.created`, `seat.joined`,
     `game.visibility`, `game.resumed`, `game.resume_failed`,
     `game.parked`, `game.finished`), at the end of a park and an abort,
     and when a driver stops on its own. A rewrite re-reads the stream
     off the event loop under a lock per game, so the last writer wrote
     the newest state; `summarize_game`'s per-file cache makes a second
     write of an unchanged stream a stat. Deleting a game's history
     deletes its row.
   - **Read** instead of the scan by the lobby's history
     (`GET /api/games`), Spectate's two lists, a person's games and
     "played with" (and the open tables that follows from), Health's
     metrics and the daily digest, and `require_room`: a person's
     running games are `state = running` rows they own, their games an
     hour are rows they own started in the last hour — no longer this
     process's memory, so a restart forgets neither. What still reads a
     directory: a running game's row is refreshed from its own stream
     when listed (its turn count moves every turn and no lifecycle event
     marks it; the game is on this box by definition), one game's page —
     a replay, a review, a hide — reads `summarize_game` through
     `game_dir` (step 5) because what follows reads the directory
     anyway. Health's per-game pilot and perf numbers are a `game_stats`
     row per game, written when it stops (step 5).
   - **The backfill** runs at every boot, in the background (the test
     app waits for it): every game directory with no row is indexed with
     the directory's mtime as `touched` — the scan's order, kept — and
     every row left `running` that no session holds (a process that died
     without parking) is rewritten from its stream. Idempotent; only the
     first boot after this shipped has work, and it logs
     `games_index.backfill dirs=… indexed=… backfilled=… reconciled=…`.
   - **The check.** `python -m fullpod_server.dbtool games [--url]
     [--home]` compares the index with a fresh scan of `HOME/games/` and,
     since step 5, the bucket's manifests, and exits 1 on any
     disagreement: a directory with no row, a row that is neither here
     nor in the bucket, a row whose summary, state, people or pin differs
     from what its local stream says now (`running` rows are listed, not
     compared), and the bucket's own (step 5).
     A test plays games through the app — created, left, parked,
     resumed, deleted — and asserts both agree and both page the same
     rows. On `fullpod-dev` (2026-10-06, after the backfill below) it
     says `agree yes`: 253 directories, 253 rows, 253 stored, nothing
     missing, extra, differing, pending or orphaned.
   - **Stage 2 needs** the `host` field written (placement, below) and
     the reconcile kept to the booting host's own rows.
5. **Every game is in the bucket; the disk is a cache.** Built
   ([#72](https://github.com/narfman0/fullpod/issues/72); `blobs.py`,
   `archive.py`, `backup.py`, `store_dump.py`). On `fullpod-dev` every
   game is in the bucket since 2026-10-06 (below).
   - **The blob layer** (`blobs.py`): `put / get / exists / list /
     delete` of byte strings by key, on two backends — an S3-compatible
     bucket through `boto3` when `BUCKET_NAME` is set (credentials,
     endpoint and region from the standard `AWS_*` variables, which
     `fly storage create` sets for Tigris and any other provider's S3
     API takes), else a directory, `FULLPOD_BLOB_DIR` (default
     `$FULLPOD_HOME/bucket`): tests, a dev box, a box without a bucket.
     Nothing in the product names a provider. Every object is zstd level
     3 (`zstandard`; Python 3.12 has no zstd of its own). Not gzip: its
     32 KB window cannot reach the previous board once a board outgrows
     it, so the 92 MB token-game stream gzips to 5.0 MB and zstds to
     0.27 MB; the 53 MB stream is 0.34 MB (`replay-notation.md` "Why a
     stream reaches 53–92 MB").
   - **The layout**: one object per regular file of the directory
     (`games/<id>/<file>.<sha256 prefix>.zst` since step 6,
     `games/<id>/<file>.zst` before it), and `games/<id>/manifest.json` —
     every file's size, sha256, mtime, stored size and key, and the
     `gen` it is. Symlinks,
     dotfiles and a rewrite's working copies (`*.orig`, `*.new`,
     `*.tmp`: `dbtool recompact` keeps `events.jsonl.orig`, #80) are
     not uploaded. The manifest is written last, so until it is the
     bucket's copy is the one before; a file unchanged since that copy
     (same sha256) is not sent again.
   - **When.** The game's index row is the marker, not a file on the
     disk: `gen` moves on whenever a rewrite of the row finds the game
     stopped and its files changed (a fingerprint of their names, sizes
     and mtimes) — a game ending, aborting, parking, and **a finished
     game's later writes**: a visibility change appends
     `game.visibility` to its stream and rewrites its row, a recompacted
     stream does too. The registry uploads the game when its session
     stops, in a task of its own off the game's; an upload records the
     gen it read first as `stored_gen`. The ops loop uploads, two at a
     time every `FULLPOD_BACKUP_INTERVAL_S` (60 s), every finished or
     parked row whose `gen` is newer than its `stored_gen` (it reads the
     games index only when a row was written since its last look found
     nothing to do, or ten minutes have passed: the store bills what
     leaves it, and a read of every row each minute was the largest
     steady share of Neon's free allowance) — so a bucket
     outage delays a backup and never fails or slows a game, and a later
     change never stays only on the disk. A shutdown's parks are
     uploaded inside the park's bound (step 6); one the bound cuts short
     is the ops loop's after the boot. Rows from before step 5 have no
     `gen` and are `backup now`'s.
   - **Every reader goes through `game_dir(id)`** (`GameArchive.game_dir`,
     `Services.game_dir`): the local directory when it is there, else —
     when the row says the game is stored — the bucket's copy fetched
     into it, every file checked against the manifest's size and sha256
     and given back its mtime. That is `history_visible` (the gate of
     `/events`, `/board?at=`, a game's info, a share link, a review,
     filing a report and its `.dck` copy, a visibility change, a hide),
     `load_events`, a resume, and `goldens import <id>`. A bucket that
     fails is a 503 that says so, not "unknown game"; a malformed id
     asks the bucket nothing. The listings, `/me/reviews` and the
     per-person counts read rows and fetch nothing.
   - **Health and the digest** read the index's rows and, per game, a
     `game_stats` document (the pilots' calls, errors, invalid actions
     and latencies; the engine's perf rollup) written when the game
     stops — no scan of every game's `*_llm.jsonl` and `events.jsonl`.
     Only a running game's are read from its directory. The boot
     backfill writes the stats of every stopped game that has none.
   - **Delete-history** removes the bucket's objects, the local
     directory and the index row.
   - **The index without a directory.** A rewrite of a game whose
     directory is not here keeps its row's summary, and the boot
     backfill's reconcile of a dead process's `running` rows no longer
     reads "no local directory" as "no game".
   - **The cache is the prune**, the first retention the volume has
     had: every hour the ops loop evicts finished games whose bucket
     copy is current (`stored_gen == gen`, and the manifest says that
     gen) by age since last read (`FULLPOD_CACHE_DAYS`, 7) and then
     oldest-read first while those games total more than
     `FULLPOD_CACHE_MB` (2048). A running or parked game, or one this
     process still holds, is never evicted. `python -m
     fullpod_server.backup prune [--days D] [--max-mb N] [--recent S]`
     runs the same retention now, from outside the server: `--days 0`
     drops every stored finished game's local copy. Since it can't see
     which games the server holds, it also spares a finished game whose
     index row was written in the last S seconds (default an hour).
   - **`dbtool games`** compares the index with the bucket's manifests
     as well as the local games: `pending` is a row whose current gen
     is not the bucket's, `orphaned` a manifest with no row, and a row
     is `extra` only when it is neither here nor stored.
   - **For #80's `recompact --drop-originals`**:
     `GameArchive.stored_is_current(id)` (and `archive.stored_is_current`
     for a CLI) says whether the bucket's copy is exactly the directory
     here — row gen = stored gen = manifest gen, every file's size and
     sha256 the manifest's. `--drop-originals` removes an `.orig` only
     where it does.
   - **The nightly store dump.** Once a UTC day, from
     `FULLPOD_STORE_DUMP_HOUR` (3), the ops loop writes the store's two
     tables, `documents` and `logs`, as zstd JSON lines to
     `store/<date>.jsonl.zst` and keeps the last
     `FULLPOD_STORE_DUMPS_KEEP` (14) — a copy of the accounts, decks,
     reports and index that does not depend on Neon's point-in-time
     restore, with no extra binary in the image (owner decision
     2026-10-06: it replaces the planned `pg_dump`). `dbtool dump` writes
     one now; `dbtool restore <key or file> [--to URL]` loads one into
     an empty store, sqlite or Postgres, and reads the counts back. Its
     test is a round trip through the bucket.
   - **`fullpod-dev`'s backfill** (2026-10-06, after #80's recompact,
     so the small form is what went up): `backup now` stored 246 games
     (369 MB read; the ops loop had already stored the 4 games played
     since the deploy, and 1 was current), 0 failed. `backup list`: 253
     games stored in `s3://fullpod-dev-games`, **31.85 MB** in all,
     against the index's 253 rows not running; the first nightly dump
     was already there. Run it over `fly ssh console` with something
     hitting `/api/status` meanwhile: the box idle-stops on HTTP
     silence, and an SSH session is not traffic.
6. **Parked games go to the bucket, and running games checkpoint every
   turn.** Built ([#73](https://github.com/narfman0/fullpod/issues/73);
   `archive.py` "Checkpoints", `GameRegistry.checkpoint_soon`,
   `park_all`). On `fullpod-dev` (2026-10-06): the deploy's smoke games
   checkpointed every turn against Tigris — 4–7 KB written, 230–720 ms
   each, off the game's task (1–4 ms against a local directory) — and a
   `fly machine restart` at turn 5 of the owner's game parked it to the
   bucket and it resumed on reload (`game.created → game.parked →
   game.resumed`; `dbtool games`: 257 rows, all stored, `agree yes`).
   The order of `game.stored` and `engine.log_uploaded` wasn't read off
   that restart: Fly's log buffer was full of a client's request loop
   for a token's card (fixed in f2957ee).
   - **A park uploads the whole directory** — the saved board, the
     stream, the engine record and the ones earlier resumes rotated
     aside, the seats' decks, the pilots' logs and prompts — inside the
     park's own 20 s bound: each game is uploaded the moment it is
     parked, so one that parks early uploads while a slow one is still
     parking. An upload the bound cuts short leaves the game parked on
     the local disk with its row's `gen` newer than its `stored_gen`,
     logged as `games.park_upload_late`, and the ops loop's first pass
     after the boot finishes it (on Fly the volume is still there). The
     engine log's upload (#81) comes after the JVM's stop, with its own
     10 s, so the two never share a bound: 20 s + the JVM's stop + 10 s,
     inside Fly's `kill_timeout` of 60 s.
   - **A resume fetches the directory through `game_dir`** when it is
     not local, then resumes exactly as before — the saved board on a
     matching pin, a replay of the record across a pin move. What the
     resume rotates (the record to `server_game_events.<n>.jsonl`, a
     `*-state.jsonl`) or deletes (`snapshot.bin` after a pin move) is in
     the bucket's manifest from the game's first checkpoint on, and
     always at its next park: every copy's manifest is the directory as
     it is.
   - **A running game checkpoints at each turn line** (owner decision,
     2026-10-06: once per turn, plus on park) — the `— Turn N —` line
     the stream records from the engine's `turn_change`. The checkpoint
     uploads what a resume reads that changed since the last copy: the
     saved board first, then the engine record, the stream last, each
     cut at its last complete line (the engine and the stream are still
     appending), so the stream has every event up to the board it is
     beside. The pilots' logs keep the last full copy's until the park.
     It runs in a task of its own on the archive's own four threads, never
     the game's and never the default pool the stream's writes go
     through, so a bucket that hangs slows no game; one checkpoint per
     game at a time, and the turns that pass while one runs make one
     more after it, for the newest turn. The board uploaded at turn N's
     line is the last one the engine wrote, at turn N−1's last top-level
     question, so a crash loses at most the turn in progress.
   - **An appended stream is uploaded whole**, not as parts. Measured on
     the largest stream on hand (a 20.9 MB game from before #76,
     re-encoded to its 4.5 MB changeset form): a checkpoint at each of
     its 16 turns compresses the whole stream in at most 6 ms to at most
     259 KB, 2.0 MB over the game, against 254 KB for the tails alone. A
     four-player CPU game played through the engine (you and three CPUs,
     twelve turns, 2026-10-06, the directory backend): a checkpoint is
     5–15 KB compressed when the board has not moved (the stream and the
     record, both whole) and 285–296 KB when it has (the saved board, a
     gzip of the Java game, is ~280 KB and does not compress further),
     in 1–4 ms of work on the archive's thread; the engine wrote a new
     board at 5 of the 12 turn lines, so about 1.5 MB over the game. The
     park's upload sent 390 KB, and the next boot fetched the 399 KB
     directory into an empty disk and resumed from the turn-12 board in
     0.12 s. The time to a real bucket is those bytes plus three or four
     requests; `game.checkpoint` logs `ms` on the box. The saved board is
     most of every checkpoint either way, and one object per file keeps
     the fetch, the manifest and every reader as they were.
   - **Objects are named by their content** (`games/<id>/<file>.<sha256
     prefix>.zst`, the manifest's `key`): a checkpoint every turn makes a
     write cut short far likelier than an upload at a stop, and an
     object written over in place would leave the manifest in the bucket
     naming bytes that don't match it. A copy is whole until the next
     manifest lands; the objects only the old one named are deleted
     after. Objects written before #73 keep their `<file>.zst` keys.
   - **After a crash** that parked nothing — an OOM kill of uvicorn, a
     host failure — the row says `running` and no session holds it. The
     checkpoint wrote the row's summary as of its turn (its turn count,
     its saved board) and `stored_gen`, so the boot backfill's reconcile
     makes it `parked` from that summary even with no directory here,
     History offers Resume, and the resume fetches the last checkpoint
     and starts from it as from a park. A game never stopped before has
     no `gen`; its first checkpoint is gen 1, and its first stop gen 2.

**The tested restore** (built with step 5): `python -m
fullpod_server.backup` (a sibling script like `load`, fixed input and
output) has three verbs. `now [--home] [--url]` uploads every game whose
row has no `stored_gen` or an older one, or whose manifest is missing,
leaving running games to their session — one line per game, then the
totals, exit 1 on a failure. `list` prints every stored game (gen, files,
stored size), the count beside the index's, and the store dumps.
`restore --to <home> [--game ID]` copies stored games into
`<home>/games/`, each file checked against its manifest, leaving a game
that is already there; an app booted on that home indexes them at its
boot backfill, and `dbtool restore` brings the accounts back. Its test is
the round trip: play a game in the test app, back it up to a bucket that
is a directory, restore into an empty home, boot an app on it, and read
the replay, the game's info, the listing and — through a report's
capture — the deck. Another plays a game, evicts it from the cache and
reads it back through each reader in turn; the S3 backend runs the same
tests against `moto`. A backup nobody has restored is not one.

**Why one game's `events.jsonl` is 53 MB** (answered 2026-10-05, #71;
`replay-notation.md` "Why a stream reaches 53–92 MB"): boards are 90–98 %
of every large stream, because each stop the human seat is asked —
auto-passed windows included — appends the engine's whole board with
every card's rules text. The 53 MB game is 4,768 boards, 76 of them
distinct, from #41's CPU loop; the largest stream now is 92 MB, a board
of 497 tokens. What it cost was memory and reads — a running game held
its stream parsed, ~0.3 GB for that one, and every keyframe read parsed
the whole file. Since #76 a board is stored as its change from the one
before: that game's stream re-encodes to 2.5 MB and 18 MB parsed
(`replay-notation.md` "Boards are changesets").

### Does a running game need a persistent disk?

No, since step 6. A deploy parks every game first and the park uploads
it. A crash — an out-of-memory kill, a host failure — loses at most the
turn in progress: each turn's checkpoint is in the bucket, and a disk
that comes back (Fly's volume) only means the resume reads the newer
local copy instead. One box on Fly keeps its volume as scratch, which
costs nothing; game hosts in stage 2, on any provider, run on ephemeral
disk.

## Stage 1: one box

### What the box is (built)

`fly.toml`: app `fullpod`, `iad`, one shared-cpu-4x / 4 GB machine with the
1536m engine heap, one 10 GB volume at `/data` (= `FULLPOD_HOME`),
`min_machines_running = 1` (#59), `/healthz` check, `[metrics]` on 9091.
The same image as `fullpod-dev`; the differences are the app name,
`FULLPOD_PUBLIC_URL` and staying up (`deploy-fly.md` §5b). What it carries
is measured: four cores carry four four-player CPU games and the heap is
not what gives out (`engine.md` "Numbers under load"), so
`FULLPOD_MAX_GAMES` is 3 and a start past it is a 503 (`game-runtime.md`
"A full box"); one person hosts two at once and starts twelve an hour
(`soft-launch-auth.md` "Games per person").

Before it takes users: the six steps above, then the rest of this stage.

### The deploy path (designed, not built)

Built: `./deploy.sh prod` (asks first, citing the "no prod deploy yet"
decision in `AGENTS.md`), `make deploy-prod`, `fly.toml`.

Not built, in order:

1. `fly launch --copy-config --no-deploy` for `fullpod`, `fly volumes
   create fullpod_data --size 10 -r iad`; the Postgres database and the
   bucket, wherever they are chosen to live.
2. Secrets on the app: `FULLPOD_DB_URL`, `FULLPOD_SECRET`, the bucket's
   keys, `ANTHROPIC_API_KEY`, `RESEND_API_KEY`, `FULLPOD_MAIL_FROM`,
   `FULLPOD_SENTRY_DSN` (the same project as dev; events carry the host as
   their environment, `app-health.md` "Sentry"), and — when Patreon is set
   up — `FULLPOD_PATREON_CLIENT_ID`, `FULLPOD_PATREON_CLIENT_SECRET`,
   `FULLPOD_PATREON_WEBHOOK_SECRET` (`patreon.md`). `OPENROUTER_API_KEY`
   only if that provider is wanted. `FULLPOD_PATREON_URL` is not a secret
   and goes in `fly.toml`.
3. `deploy-prod.yml`, the shape of `deploy-dev.yml`: push to
   `deploy/prod` (the name `deploy-fly.md` §7 kept free), CI as a reusable
   workflow, the pin-on-the-fork preflight, the look at live games before
   a pin move, `./deploy.sh prod -y`, the smoke game. Two differences:
   **the SHA must already be on `deploy/dev`** (an ancestor check, first
   step — prod ships what the dev box ran, never `main` directly), and
   its own token: `FLY_API_TOKEN_PROD`, app-scoped to `fullpod`, so the
   dev token cannot deploy prod.
4. Two CI accounts on prod (`ci`, `ci-guest`) and their tokens as
   `FULLPOD_SMOKE_TOKEN_PROD` / `FULLPOD_SMOKE_GUEST_TOKEN_PROD` — the
   smoke game is private and theirs (`deploy-fly.md` §9).
5. `next` gains prod's row (the skill says so already); the triage run
   reads both queues.

Who pushes `deploy/prod` is a decision (below): the "promote" word in
`AGENTS.md` covers `deploy/dev` only. The provider-specific part is steps
1–3; on GCP they are the same list against Cloud Run, Compute Engine and
Secret Manager ("Running it on GCP").

A promotion still replaces the one machine: every live game parks and
resumes a minute later (`game-runtime.md` "A promotion parks live games").
On one box that is the cost of a deploy and it is accepted; removing it is
stage 2.

### Being told the box is unwell (partly built)

Built: the daily digest by email, the owner's lobby pills
(`app-health.md` "Owner alerts"), `/metrics` scraped by Fly
(`app-health.md` "Saturation"), Sentry on `fullpod-dev`
(`FULLPOD_SENTRY_DSN`, `app-health.md` "Sentry").

The gap: **every one of those is the box reporting on itself.** A box
that is down sends no digest, and a box that is full says so only to an
owner who is looking at the lobby.

Designed, not built:

- An outside check of `/healthz` and of `/api/status.engine == "ready"`
  that reaches the owner's phone. Which service is a decision.
- The saturation conditions become notices through the path the digest
  already uses (`Sender.notify`), raised by the ops loop, once per
  condition per day: thinks at their cap over 10% for ten minutes
  (`fullpod_cpu_think_timeouts_total / fullpod_cpu_thinks_total` — the
  number `engine.md` says moves `FULLPOD_MAX_GAMES`), any
  `fullpod_games_refused_total{reason="full"}` in the hour, an engine
  restart, disk under 1 GB, a bucket upload that has not succeeded in 36
  hours. In the app rather than as dashboard rules so they are tested
  like code, identical on every box and on every provider.

### Sign-in (built; the posture is a decision)

Anyone may sign up on every box (owner decision, 2026-12-09): any address
gets a magic link, mailed through Resend, and the account is created when
it is clicked, so every account is a confirmed address. There is no
allowlist and no sign-in without proof of the address
(`soft-launch-auth.md`). Bootstrapping is the owner's first link, copied
from the server log if Resend is not set up yet.

Public is still a product decision beyond that: the game behind an email
wall is what the Fan Content Policy forbids once there are ads
(`plans.md` "Ads"). The
model calls a player triggers themselves (a gameplan, a strengthen pass, a
review) are counted per account per hour already (`credits.md` "How
often", #66), in memory; the games-an-hour count is over the `games`
index (step 4), so a restart forgets that one no longer.

### What one request may cost (built, #132)

Rule: no request, socket message or pilot decision that a non-owner
account (or a signed-out visitor) can send does work that grows with the
whole box — every user, game, table, report, follow, deck or usage row —
or with one game record's size, unless something bounds it. The bound is
one of these:

- a rollup or index (one read, whatever the box holds);
- a read filtered to the caller;
- a cap per account;
- the read gate (`read_gate.py`: charged, one at a time per reader, in a
  thread, one encode at a time box-wide);
- a thread and a shared answer (`shared_read.py`).

Six security reviews found one more route each time a list like this was
missing. It is kept true route by route: a new route, or a new store read
in an old one, takes its line here. "Loop" means the event loop; "thread"
means `asyncio.to_thread`.

**Games** (`routes/games.py`, `routes/share.py`):
- `GET /api/games` (History) and `GET /api/users/{id}/games`: the caller's
  index rows (filtered by `people`), paged in a thread. Spend comes from
  `usage_rollups` for the page's games only
  (`cost-and-usage.md` "Rollups"); it used to come from the whole ledger,
  on the loop.
- `GET /api/games/{id}` and the share info read: an in-memory fold
  (`InfoFold`), or for a record on disk its kept summary and its last
  line. A private game's index row refuses a stranger before the record is
  read or fetched.
- `/events`, `/board` and their share twins: the read gate (#126, #128,
  #130).
- `POST …/visibility` on a stopped game: appends one line, then the read
  gate and the encode slot for the row's rewrite. At most 12 changes per
  game an hour.
- `POST …/resume`: the record is read in a thread inside the encode slot
  (`GameRegistry.resume_off_loop`). At most `RESUMES_PER_HOUR` (20) per
  account. Running games are capped (`require_room`). With
  `?opponent=llm`, counting the plans to generate is a second whole-record
  read (`plans_on_resume`), also in the encode slot, and only after every
  refusal that needs no record, the hourly limit included (#134).
- `POST /api/games`: capped at running games per account and games per
  hour. `check_budget` reads rollups.
- `POST …/cpu-speed`, `…/skip`, `…/pause`, `…/concede`, `DELETE`:
  constant work.
- `DELETE …/history`: host only; one filtered read.
- `POST …/hide`: the visibility rule's read, as for info.

**The game socket** (`/ws/games`):
- At most 12 sockets per account, and at most `SOCKET_JOINS_PER_MINUTE`
  (30) joins a minute per account. Past either, the socket closes with
  4429.
- A long backlog or fold goes through the read gate. The fold plan is
  decided once, in `_join`, with the cached fold held, so a fold the cache
  drops mid-join is never refolded uncharged.
- Chat: 5 messages per 10 s per seat.

**Tables** (`routes/tables.py`):
- `POST /api/tables`: at most 3 open per host and 20 an hour. The count
  and the create are one step per host.
- `GET /api/tables`: three reads filtered to the caller (invites, hosts it
  knows, its own seats), in a thread.
- Invites: someone the host knows; at most 12 per table and 30 per host an
  hour.
- Table sockets: 12 per account.
- `sweep_idle` reads the open tables once a minute, in a thread. Their
  number is bounded by the per-host cap.
- Closed tables are deleted after a week.

**People and Spectate:**
- `GET /api/people/search`: every account's name is read once per 30 s
  (or when a name changes) and shared. Each search scans that list in
  memory and reads at most 20 people, in a thread.
- `GET /api/people`: in a thread. The account's follows are capped at
  `MAX_FOLLOWING` (500).
- `GET /api/spectate`: one walk of the index per 10 s (or when the index
  changes), shared by every viewer.

**Reports, reviews and generation:**
- `POST /api/reports`: 10 an hour and 20 open per account. The capture
  (the stream's dicts, its window, provenance and perf) runs in a thread.
- `POST /review`: a stored review is one document read. A new review is
  gated by plan, budget, credit and the hourly count, and its record is
  read in a thread.
- Gameplan and strengthen: the same gates, plus one pass at a time.

**Accounts:**
- Decks: 500 per account.
- Personal access tokens: 20 per account.
- `/api/me` and `/api/me/credits`: the account's rollup, plus its own
  credit rows, in a thread.
- Sign-in links: limited per address, per email and by the box's daily
  mail cap.

**Per LLM decision** (`pilot.py`): the budget and autopilot checks are
one rollup read and one account read. The usage record is the row, three
rollup writes and the account's charge, which moves the cached balance by
its own row. Both run in a thread.

**Owner only, and whole by design:**
- `GET /api/usage`, `/api/admin/health`, `/api/admin/metrics`,
  `/api/admin/users` and the daily digest read the whole ledger or user
  list, in a thread.

**Known and accepted:**
- On sqlite a filtered read is a scan of its collection, done by SQLite in
  C and off the GIL. Postgres has the index.
- Unused sign-in link documents are never deleted. Their number grows
  with the daily mail cap, not with any one account's requests.
- A finished game stays in memory until the machine stops (#128).
- The follow cap's count-then-write isn't atomic, so follows sent at once
  can pass 500 by the number sent at once.

Measured with the round-6 harness (`serve6.py`, 8 threads), before → after:

| Flood | Loop lag p90 | Running game's append p90 | Third party's info read (median) | Notes |
|---|---|---|---|---|
| 32 History loads at once, 20k usage rows | 946 ms → 3.9 ms | 661 ms → 3 ms | 2.5 s → 7 ms | 600 loads took 39 s before; 20,000 took 21 s after |
| 32 visibility flips at once, 4.5 MB record | 542 ms → 3.3 ms | 366 ms → 3.2 ms | 2.6 s → 14 ms | — |
| 3,000 table creates by one account | — | — | — | Before: all succeeded, and a bystander's lobby blocked the loop 21 ms with 3,000 open tables (104–155 ms at 10,000). After: 3 succeed, and the lobby takes 3 ms |
| 12 sockets rejoining a 199-event tail, 2,000 tries | 7.8 ms → 1.2 ms | — | — | Before: 1,989 tails sent in 9 s. After: 22 sent, the rest closed 4429 |

## Stage 2: a front tier and game hosts (designed, not built)

### When

The six steps above come first regardless. After them, two separate
triggers:

- **The split itself (one front, one game host)** is worth doing for
  deploys alone: today a change to a lobby page parks every live game;
  split, only a change to the game driver or the engine does. It can be
  tried on one machine first — the two roles as two processes on one
  box, talking over loopback through exactly the interfaces below.
- **A second game host** waits until one larger game host has been
  tried. The measured limit is CPU, not heap (`engine.md` "Numbers under
  load"): a CPU seat's think wants a core. A bigger machine is a config
  edit plus `FULLPOD_JVM_HEAP_SEAT` and the cap, re-measured with `make
  load`. More hosts start when the largest one the owner will pay for
  still shows thinks at their cap above ~10% at its cap, or refuses
  games in ordinary evenings, or when one host's failure taking every
  game down has become unacceptable.

### The shape

```
            players (HTTPS + websockets)
                      │
           ┌──────────▼──────────┐   one public entry
           │  front tier (1..n)  │   stateless; small machines
           │  lobby, sign-in,    │
           │  decks, history,    │──── Postgres: documents, games index,
           │  tables, admin,     │     hosts, placement, LISTEN/NOTIFY
           │  game proxy         │──── bucket: finished/parked games
           └──────────┬──────────┘
                      │ private network, shared secret
       ┌──────────────┼──────────────┐
┌──────▼──────┐ ┌─────▼───────┐ ┌────▼────────┐
│ game host 1 │ │ game host 2 │ │ game host n │  stateful; sized by cores
│ JVM + game  │ │             │ │             │  ephemeral scratch disk
│ driver      │ │             │ │             │
└─────────────┘ └─────────────┘ └─────────────┘
```

One image, two roles chosen by an environment variable
(`FULLPOD_ROLE=front|game`, default both — today's box and every dev
setup). The role decides which routers `create_app` mounts and whether
the seat engine starts.

### The front tier

Static files, sign-in, the lobby, decks and the deckbuilder, history,
replays and reviews (from the bucket via step 5), people, plans, Patreon,
admin, reports, the table lobby, and the proxy for game traffic. Short
requests against Postgres and the bucket: one small machine should serve
hundreds of concurrent players and thousands of idle ones (an estimate;
`load` measures games, not the lobby). It runs two for availability, not
capacity — with one, its failure makes running games unreachable too.
Deploys are rolling and no game notices. LLM calls the front makes
(gameplans, deck strengthening, reviews) are I/O and stay there.

### Game hosts

The JVM and the Python game driver, which must be together: the driver
and the engine share the game directory (the driver writes each seat's
`.dck` and hands the engine its path; the engine writes the record and
`snapshot.bin`, which the driver tails and reads; `xmage_game.py`), and
the driver holds the game's websockets, the LLM pilots and the event
stream. A host serves only game routes and only to the front.

**Its cap counts CPU seats, not games.** An XMage-AI seat's think is a
thread that wants a core; a human seat costs the engine almost nothing,
an LLM seat waits on the model. The measured case was one human and
three CPU seats, four cores carrying four games, Fly's slower shared
cores capped at three — nine CPU seats. `FULLPOD_MAX_GAMES` becomes
`FULLPOD_MAX_CPU_SEATS` (per host) with a smaller per-game floor for the
JVM's own cost, both re-measured with `load` on the host's machine size.
Dedicated cores (a performance machine on Fly, a compute-optimised VM on
GCP) raise it.

Adding a host adds capacity; removing one is a drain. A game is objects
in one JVM's heap for its whole life, so hosts are slots a game is
placed into, never a pool requests are balanced across.

### Routing: Postgres decides, the front carries

Two Postgres tables beside the documents (placement's locking is Postgres's; a single box, with one host, needs none of it):

- **`hosts`**: id, private address, heartbeat time, CPU seats in use,
  cap, engine pin, draining. Each host writes its row every ops tick
  (5 s).
- **`games`**: step 4's index, with the host that holds a running game.

What each need becomes:

| need | how |
|---|---|
| which host holds game X | the `games` row |
| a new game goes where there is room | one statement: `UPDATE hosts SET seats_used = seats_used + $k WHERE id = (SELECT id FROM hosts WHERE heartbeat > now() - interval '15 s' AND NOT draining AND seats_used + $k <= cap ORDER BY seats_used LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id, address` — two fronts never overbook one host; none returned is today's "every table is taken" |
| a parked game resumed twice at once | `UPDATE games SET state = 'running', host = $h WHERE id = $g AND state = 'parked'` — one caller wins; the other reads where it went |
| the table lobby stays live across fronts | `LISTEN`/`NOTIFY` on the table's channel, where `TableStore.hub` is in-process today |
| a person's games at once, games an hour | counts over `games` rows, not one process's memory (built in step 4) |
| the link and sign-in rate limits, a person's model calls an hour | a counted window in a table (an insert and a count in one statement), not `MagicLinks._rate`; also survives a restart |
| the daily digest is sent once | the existing "once per date in `ops`" record as a conditional write |

**The front carries game traffic.** Every connection lands on the front,
the game websocket included. For a route with a game id —
`/api/games/{id}…`, `/ws/games/{id}`, a live spectate — the front reads
the `games` row and forwards to the host's private address: plain HTTP
through `httpx`, the websocket as two sockets with messages passed both
ways (`websockets`); both are already dependencies. The front
authenticates the person and passes who they are in a header signed with
a secret only fronts and hosts share; a host accepts nothing else, and is
never reachable from outside. Costs: two sockets per player on the front
(cheap for async Python), one in-region hop (around a millisecond against
decision waits of tenths of a second), and a small proxy — about a day.

**A table** is a Postgres document already; with `NOTIFY` its join page
works on any front, so a table belongs to no host. The host is chosen
when the table *starts*, by the same placement; a table that finds every
host full at start gets today's 503 and stays open.

### Parked games, and a host that is gone

A parked game is held by no host: its row says `parked` and its directory
is in the bucket (step 6). A resume is a start — placement, a fetch, and
the resume exactly as today: from the saved board when the host's engine
pin matches the board's, by replaying the record when it does not
(`save-resume.md` "Across an engine pin"); placement of a resume prefers a
host on the board's pin.

A host that dies without parking leaves `running` rows behind a stale
heartbeat. A front asked for one of its games marks it parked and resumes
it from the last copy in the bucket — the checkpoint of its last turn
(step 6, built), which is why a running game's saved board is uploaded
while it runs, not only on park.

### A deploy drains one host at a time

1. `client.py drain <host>` sets `draining`: placement skips it, its
   games play on.
2. Wait for them to end, up to a deadline (the 15 minutes `--wait-quiet`
   uses today). A game that finishes, finishes on the engine it started
   on — the only way a **pin-bound** game (an XMage-AI seat, or a record
   that starts mid-game) survives a pin move at all.
3. At the deadline, park what is left. Replayable games resume on a host
   already on the new build; pin-bound ones on a pin move end with
   `engine_changed`, as now, and the wait kept that number small.
4. Replace the host, wait for healthy and the smoke game, undrain, next.

Fronts deploy rolling, without any of this. During a pin move the fleet
runs two pins, which is what pin-preferring placement is for.

### What stays per process

Prometheus counters (each scrape is labelled by instance; dashboards
sum), flags (read from the store on every call already), the engine's
own state. Everything else that is in process memory today is in the
routing table above.

### Order

1–6. The volume becomes scratch (above).
7. The limiter and the per-person counts in the store; `NOTIFY` for
   tables.
8. The roles: `FULLPOD_ROLE`, the host's heartbeat, placement, the front's
   proxy and signed header — first as two processes on one box.
9. The cap in CPU seats, re-measured.
10. A second machine: one front, one game host, on `fullpod-dev`.
11. The drain and the deploy workflow that drives it.
12. More hosts, by hand; starting and stopping them automatically behind
    one small interface per provider, later.

### What stays provider-specific

With containers, Postgres, the S3 API and routing in our code, three
things are left: where the containers run (a deploy config), the private
network and the one public entry, and starting or stopping a game host.
The first version of the last is a fixed number of hosts changed by hand,
which needs no provider API at all.

## Running it on GCP

From `hosting-options.md` (2026-09-15; written against the five-JVM
engine, prices from memory — confirm in the calculator before choosing):

- **App Engine does not fit.** Standard cannot run the JVM beside Python
  and is not built for hour-long connections. Flexible runs any container
  but bills at least one VM around the clock (estimated ~$115/month at
  2 vCPU / 8 GB) and its autoscaler stops instances on its own schedule,
  which a game host must never be subject to.
- **Front tier: Cloud Run.** Any container, websockets, request-based
  billing that costs nothing while nobody is connected, min instances for
  latency when wanted. One limit matters: a connection lasts at most 60
  minutes, so a game's socket is cut once an hour — the client already
  reconnects and catches up with `?since=` (`game-runtime.md`), which
  makes that a blip.
- **Game hosts: Compute Engine VMs.** Long-lived, CPU-bound, stopped only
  after a drain — what a VM is for. 4+ vCPU per the load numbers; spot
  VMs are cheap but give ~30 s of notice, tight for parking.
- **Postgres**: Cloud SQL (the smallest instance was estimated ~$10/month
  and is marked for development) or Neon, which runs anywhere and is the
  less coupled choice.
- **Bucket**: Cloud Storage through its S3-compatible API (HMAC keys), so
  the same client code as Tigris or R2.
- **The private network**: Cloud Run reaches the VMs through Direct VPC
  egress; the VMs have no external address.

**Cost, honestly**: more than Fly for this shape. A 4-vCPU on-demand VM is
of the order of $100/month list per game host while it runs, before
sustained-use or committed discounts; Fly's shared-cpu-4x / 4 GB is about
$22. The design keeps that a deploy decision: the same images run on Fly
now and on GCP later.

## Rejected

- **A pool of web servers in front of a pool of remote JVMs.** The game
  driver is Python and lives beside the web routes, so a remote JVM would
  split each game across two machines (either one failing ends it), need
  the shared game directory moved onto the engine socket (an engine
  change: decks, record and saved board over the wire), and still pin the
  game's websockets to the web node running its driver — two sticky
  tiers instead of one.
- **`fly-replay`** (Fly's proxy re-sending a request to a named machine).
  It works on Fly only, and the front proxy does the same job anywhere.
- **Load-balancer stickiness.** It pins a *client* to a machine; the key
  here is the *game* — a second game or a spectator belongs elsewhere.
- **Clients connecting straight to a game host.** Every host would need a
  public address, a name and a certificate: more operations, more
  provider-specific, and a second place that authenticates people.
- **App Engine**: above.

## Decisions the owner has to make

Decided items keep their number, because issues cite them by it.

1. **Lift "no prod deploy yet"**, and say what has to be true first —
   the six steps and stage 1 are the proposal.
2. **Where Postgres lives** — decided for `fullpod-dev` (owner,
   2026-10-05): **Neon**, on its free tier (0.5 GB, 100 compute-hours a
   month; the store is 0.8 MB). Not Fly Managed Postgres: its smallest
   plan is $38/month, more than the box it would serve. Neon runs
   anywhere, so it does not tie the store to Fly. It suspends after five
   idle minutes, so the first request after a quiet spell pays a cold
   start; step 1's latency measurement includes that one. Prod's database
   is still open and goes with decision 5.
3. **The bucket** — decided (owner, 2026-10-05): **Tigris**, created
   with `fly storage create`, which sets the S3 endpoint, keys and
   `BUCKET_NAME` as the app's secrets. Its storage costs $0.02/GB-month
   and it charges nothing for egress. The backup lives with the
   machines' provider for now; moving it is a change of endpoint and
   keys.
4. **The S3 client** — decided (owner, 2026-10-05): **`boto3`**, which
   reads Tigris's `AWS_*` secrets with no configuration of its own. In
   the lockfile since step 5 (#72), with `zstandard`; the image installs
   both from it.
5. **Where prod runs first**: Fly (today's tooling, cheapest) or GCP
   (Cloud Run front, Compute Engine host) — after the calculator.
6. **Invite-only or public** at launch. Invite-only is what the code is;
   public needs the sign-in wall rethought and a privacy policy and terms
   (the per-account count on model calls, #66, is built).
7. **Who pushes `deploy/prod`**, and on what word.
8. **A domain**, or the provider's. `FULLPOD_PUBLIC_URL`, magic links,
   the Resend sender domain and Patreon's URLs all hang off it — cheaper
   to choose before the first link is mailed. Moving providers is also
   invisible to players only behind a domain of our own.
9. **What reaches the owner's phone when the box is down.**
10. **The game host's machine size**, and whether prod starts one size up
    so the first full evening is not the first test.
11. **Patreon before or after launch** (`patreon.md` "Known limits").
12. **The money ceiling** that makes "one bigger game host" stop being
    the answer.

## Open questions

- **How often a running game's saved board is uploaded** — answered
  (owner decision, 2026-10-06; step 6): once per turn, at the turn line,
  plus the park. A crash loses at most the turn in progress, and a
  checkpoint costs a few hundred KB and a handful of requests per game
  per turn.
- **Latency of the store a network away.** Every authenticated request
  reads the session and the user; on sqlite that is microseconds. Whether
  it needs a short in-process cache is a measurement on the dev box.
- **Connections to Postgres.** Every front and host holds a few; fine at
  this scale, a pooler past a few dozen machines.
- **What a four-player game with LLM seats costs a host.** Not measured
  (model policy); `engine.md` infers less than a CPU seat. The cap is
  sized on CPU games.
- **The front's real capacity.** "Hundreds" is an estimate; `load` drives
  games, and a lobby-and-proxy load run is part of step 10.
- **Regions.** One region is assumed throughout; a second is this design
  plus a database far from one of them.
