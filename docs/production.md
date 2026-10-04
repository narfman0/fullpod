# Production: one box first, then more than one — design (2026-10-04)

What `fullpod` (prod) is, what has to exist before it takes users, and how
it becomes more than one machine. `deploy-fly.md` is how the image and the
dev box are built and promoted; this is what is different about a host
other people depend on. Nothing here is deployed: "no prod deploy yet"
(`AGENTS.md`) holds until the owner lifts it, and the `fullpod` app does
not exist on Fly.

Every section says which of its parts are **built** and which are
**designed, not built**. The work is tracked by one issue
([#63](https://github.com/narfman0/fullpod/issues/63)); this file is the
design it points to.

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

Everything a person owns is on that one volume:

| what | where | how it is read |
|---|---|---|
| users, sessions, links, tokens, allowlist (`auth`, `users`), decks, AI decks, gameplans, reviews, strengthen, tables, follows, flags, `ops`; the `usage`, `credits` and `access_requests` logs | `fullpod.sqlite3` (the `DocumentStore`, `storage.py`) | by key or a whole-collection `list` |
| every game: `events.jsonl`, the engine record, `snapshot.bin` | `games/<id>/` | by path; **the lobby's history is a scan of these directories** (`history.py` `summarize_game`, cached per file) — there is no game index in the store |
| problem reports | `games/reports/<id>.json` | glob |
| the cookie/token HMAC secret | `secret` (unless `FULLPOD_SECRET` is set) | once per process |
| engine log, classpath cache | `engine/`, `classpath/` | rebuilt on boot, not worth keeping |

Card data, the engine and the golden decks are in the image, not on the
volume.

### Backup off the box (designed, not built)

A Fly volume lives on one host. Fly's snapshots of it are copies on Fly of
a volume on Fly; nothing a person owns exists anywhere else. Before the
box takes users:

- **A finished game leaves the box when it finishes.** On `game.finished`
  the game directory is uploaded to an S3-compatible bucket under
  `games/<id>/`, the files as they are (the stream is already the
  replay). A parked game's directory goes the same way when it parks —
  that is the copy stage 2 resumes from, and it costs nothing to start
  now. An upload that fails is retried by the ops loop (a marker file per
  uploaded directory; the sweep uploads what has none), so a bucket outage
  delays a backup and never fails a game.
- **The document store is copied daily.** `sqlite3`'s online backup API
  (`Connection.backup`) writes a consistent copy while the server runs; it
  goes to `db/fullpod-<date>.sqlite3`, with the reports directory beside
  it. Keep 30. The ops loop runs it after the digest, once per date, the
  date recorded in the `ops` collection as the digest's is.
- **`FULLPOD_SECRET` becomes a Fly secret on prod.** Generated into the
  volume it is one more thing a restore has to carry, and a restore
  without it signs everyone out and voids every access token. As a secret
  it survives the volume — and stage 2 needs it shared anyway.
- **A restore that is tested.** `python -m fullpod_server.backup restore
  --to <home> [--date D]` (a sibling script like `load`, not a
  `client.py` verb: it runs where the volume is, not against the API)
  pulls the store, the reports and the game directories into an empty
  home. The test is a round trip: play a game in the test app, back up to
  a bucket that is a directory, restore into a second home, boot an app
  on it and read the game's replay and the deck. A backup nobody has
  restored is not one. `backup now` and `backup list` are the other two
  verbs, with fixed output.
- **Game directories are never pruned today.** `deploy-fly.md` §5 planned
  "prune older than N days or ship to Tigris"; neither exists. Once a
  directory is in the bucket, the volume's copy of a finished game can go
  after N days and be fetched back on a read — that fetch is stage 2's
  "finished games read from the bucket", so the prune waits for it. At
  ~MBs a game 10 GB is not close.

Not chosen here (owner's): the bucket provider and the S3 client — below.

### The deploy path (designed, not built)

Built: `./deploy.sh prod` (asks first, citing the "no prod deploy yet"
decision in `AGENTS.md`), `make deploy-prod`, `fly.toml`.

Not built, in order:

1. `fly launch --copy-config --no-deploy` for `fullpod`, `fly volumes
   create fullpod_data --size 10 -r iad`, the bucket.
2. Secrets on the app: `ANTHROPIC_API_KEY`, `RESEND_API_KEY`,
   `FULLPOD_MAIL_FROM`, `FULLPOD_SECRET`, the bucket's keys, and — when
   Patreon is set up — `FULLPOD_PATREON_CLIENT_ID`,
   `FULLPOD_PATREON_CLIENT_SECRET`, `FULLPOD_PATREON_WEBHOOK_SECRET`
   (`patreon.md`). `OPENROUTER_API_KEY` only if that provider is wanted.
   `FULLPOD_PATREON_URL` is not a secret and goes in `fly.toml`.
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
`AGENTS.md` covers `deploy/dev` only.

A promotion still replaces the one machine: every live game parks and
resumes a minute later (`game-runtime.md` "A promotion parks live games").
On one box that is the cost of a deploy and it is accepted; removing it is
stage 2's drain.

### Being told the box is unwell (partly built)

Built: the daily digest by email, the owner's lobby pills
(`app-health.md` "Owner alerts"), `/metrics` scraped by Fly
(`app-health.md` "Saturation" — not yet seen scraped on a box),
`FULLPOD_SENTRY_DSN` once a Sentry project exists and the box has the
secret (`app-health.md` "Sentry").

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
  restart, disk under 1 GB, a backup that has not succeeded in 36 hours.
  In the app rather than as Grafana rules so they are tested like code
  and identical on every box.

### Sign-in (built; the posture is a decision)

As `fly.toml` stands prod is invite-only: `open_signin` is a flag that
defaults off and is stored per app, so the dev box's setting never comes
along; an address not on the allowlist gets no link and lands in the
owner's access requests; links are mailed through Resend
(`soft-launch-auth.md`). Bootstrapping is the owner's first link, copied
from `fly logs` if Resend is not set up yet.

Public is a different product decision, not a flag flip: the game behind
an email wall is what the Fan Content Policy forbids once there are ads
(`plans.md` "Ads"), `open_signin` drops proof of the address, and the
gameplan route still wants a per-account rate limit before strangers can
call it (`ai-opponents.md`).

## Stage 2: more than one box

All of it designed, none built, and parked on the trigger below.

### When

Not before one larger machine has been tried. The limit that was measured
is CPU, not heap (`engine.md` "Numbers under load"): a CPU seat's think
wants a core. A bigger machine is a `fly.toml` edit plus
`FULLPOD_JVM_HEAP_SEAT` and `FULLPOD_MAX_GAMES` (re-measured with `make
load` against it), and it keeps everything below unnecessary. Stage 2
starts when one of these is true:

- the largest machine the owner will pay for still shows thinks at their
  cap above ~10% at its `FULLPOD_MAX_GAMES`, or refuses games as full in
  ordinary evenings;
- a deploy parking every game for a minute has become unacceptable (a
  drain needs a second machine to drain to);
- one machine's failure taking the whole product down has.

### The engine shards

A live game is objects in one JVM's heap and a `GameRegistry` entry in
one uvicorn process. It cannot be spread; it can be placed. N machines,
each exactly today's box: its own uvicorn, its own JVM, its own volume as
scratch (the live game directories, the engine log). `FULLPOD_MAX_GAMES`
stays per machine, because it is that machine's heap and cores.

What is shared moves off the volume:

| today | becomes |
|---|---|
| `fullpod.sqlite3` | Postgres, `FULLPOD_DB_URL` |
| history by scanning `games/` | a `games` collection: one document per game — id, **machine**, state (running / parked / finished), pin, seats and their people, visibility, the summary `summarize_game` computes — written at create, park, resume and finish |
| reports as files under `games/reports/` | a `reports` collection |
| `secret` on the volume | `FULLPOD_SECRET` (stage 1) |
| finished and parked game directories | the bucket (stage 1) |
| table fan-out (`TableStore.hub`), the link limiter, the hourly game count: process memory | below |

**What `PostgresStore` is today.** It implements the whole `DocumentStore`
protocol on two tables (`documents` as JSONB by `(collection, id)`, `logs`
by sequence), so every collection in the first row of stage 1's table
works on it by changing the URL, and the image already installs the
driver (`--extra postgres`). What it is not: exercised. Its conformance
test runs only when `FULLPOD_TEST_PG_URL` is set, and nothing sets it —
not `make check`, not CI. It holds one connection per thread with no pool
and no retry, so a connection the database drops is an exception on the
next call; `list` returns a whole collection and several callers filter
in Python (a table by its code, a person's reviews), which is a local
page read on sqlite and a round trip of everything on a database a
network away. First work, before any routing: Postgres in CI's test job,
a retry on a dead connection, the store's protocol gaining a filtered
read for the callers that scan, and a week of `fullpod-dev` on it.

### A game's requests go to the machine that holds it

Fly's proxy load-balances; any machine can receive any request. A machine
that is not the game's answers with the `fly-replay: instance=<machine
id>` response header and the proxy replays the request there. The
websocket upgrade is an ordinary GET, so it replays the same way.

- **Carried**: a machine knows its id from `FLY_MACHINE_ID`. Creating a
  game writes it into the game's `games` document.
- **Looked up**: one dependency in front of every route with a `game_id`
  — `/api/games/{id}…`, `/ws/games/{id}`, `/api/share/games/{id}…`,
  review. Game in this process's registry: serve. Otherwise read the
  `games` document: `running` on another machine → `fly-replay` to it.
  `finished` → serve from the local directory, or fetch it from the bucket
  into the scratch volume and serve; any machine can. `parked` → below.
  The local-registry check comes first, so a game's own machine never
  pays the lookup.
- **A new game** is taken by the machine the request reached if
  `require_room` passes there. If that machine is full it reads the
  `machines` collection — each machine's heartbeat every ops tick: games
  running, cap, pin, draining — and replays to one with room; 503 "every
  table is taken" only when none has.
- **Tables** are documents already; what is not is `hub`, the wake-up for
  the join page's socket. A table is pinned to the machine that created it
  (`machine` in its document) and `/api/tables/{code}…` and
  `/ws/tables/{code}` replay there, so the hub stays in memory and the
  game starts where its table is. A table whose machine is full at start
  gets today's 503 and stays open.
- **Lobby, history, spectate lists, people, decks, plans**: read from
  Postgres, answered by whichever machine was asked. The spectate list's
  `live` is the `games` documents in state `running`, not one registry.
  Watching one goes through the game's own routes and so replays.
- **The keepalive** dials the public URL, which now reaches any machine.
  It has to hold up *its own* machine: the dial carries
  `fly-force-instance-id`. With `min_machines_running = 1` the first
  machine never stops; the others stop when idle, as the dev box does.

### Parked games, and a machine that is gone

A parked game is held by no process, so no machine owns it: its `games`
document says `parked` and its directory is in the bucket (stage 1 puts
it there on park). A resume is a start: the machine that receives it
checks room, fetches the directory, and resumes exactly as today — from
the saved board when its pin matches the board's, by replaying the record
when it does not (`save-resume.md` "Across an engine pin") — then writes
itself into the document. Two resumes of one game on two machines is the
race `require_room`'s "nothing awaited" prevents inside one process; here
it is a conditional write: `parked → running on M` succeeds for one
caller, and the other reads the new state and replays to M.

A machine that dies without parking (host failure, an out-of-memory kill)
leaves `running` documents with nobody behind them. Its heartbeat stops;
a machine asked for one of its games sees a stale heartbeat, marks the
game parked, and resumes it from the last copy in the bucket. What is in
the bucket is then what the game is, which is why the saved board has to
be uploaded while a game runs and not only when it parks — how often is an
open question, because it is the game's loss window against a write per
game per interval.

### Finished games are read from the bucket

History is the `games` collection. A replay, a share link or a review of
a game whose directory is not on the machine asked fetches it from the
bucket to scratch and serves it from there; scratch is a cache and is
swept by age. This is also what lets stage 1's volume prune finished
games.

### A promotion drains one box at a time

Today a deploy replaces the machine and parks its games. With two or more:

1. `client.py drain <machine>` sets `draining` in that machine's
   heartbeat: it takes no new game or resume (placement skips it) and its
   lobby requests still answer.
2. Wait for its games to end, up to a deadline (the 15 minutes
   `--wait-quiet` uses today). Games that finish, finish on the engine
   they started on — which is the only way a **pin-bound** game (an
   XMage-AI seat, or a record that starts mid-game) survives a pin move
   at all.
3. At the deadline, park what is left. Replayable games resume on a
   machine that is already on the new build; pin-bound ones on a pin move
   end with `engine_changed`, as now, and the wait is what kept that
   number small.
4. Update that machine, wait for healthy and the smoke game, undrain,
   next machine.

`fly deploy`'s rolling strategy does not know about step 2, so the
workflow drives machines itself (`fly machine update --image`), one at a
time. During a pin move the fleet runs two pins: a saved board resumes
only on a machine whose pin wrote it, so placement of a resume prefers a
matching pin and falls back to a replay.

### What is in process memory today

- **`MagicLinks._rate`** (link requests per address and per IP, password
  attempts, the hourly game count): a dict in one process. On N machines
  each limit is N times looser and a restart forgets it (already a known
  limit). It becomes a counted window in the store — an append and a
  count in one statement — which also survives a restart on one box.
- **`require_room`, the box's cap**: stays per machine. **One person's
  games at once** becomes a count of `running` `games` documents they
  host; **games an hour** a count of documents created in the hour — both
  from the index, so neither depends on which machine asked.
- **The daily digest and the daily backup** are "once per date, recorded
  in `ops`": on N machines the record has to be a conditional write so
  one machine sends it. The digest's numbers come from the store and the
  index, not from one machine's directory scan.
- **Prometheus counters** are per process and stay so; Fly labels each
  scrape with its instance, and the dashboards sum.
- **Flags** are read from the store on every call and need nothing.

### Order

1. Postgres exercised (CI, retry, filtered reads), then `fullpod-dev` on
   it.
2. The `games` index written alongside the directory scan, compared, then
   read instead of it; reports into the store.
3. The limiter in the store.
4. Bucket reads for finished games; the volume prune.
5. Routing: the lookup dependency, `machines` heartbeats, placement,
   tables pinned — tested on `fullpod-dev` with two machines.
6. The drain and the workflow that drives it.

Steps 1–4 are each worth having on one box and change nothing a player
sees; only 5 and 6 are the second machine.

## Decisions the owner has to make

1. **Lift "no prod deploy yet"**, and say what has to be true first —
   this document's stage 1 list is the proposal.
2. **Invite-only or public** at launch. Invite-only is what `fly.toml`
   and the code are; public needs the sign-in wall rethought, a privacy
   policy and terms, and the gameplan rate limit first.
3. **The bucket**: Tigris (`fly storage create`, keys land as Fly
   secrets, same bill) or another S3-compatible store — and whether the
   backup living with the same provider as the volume is acceptable.
4. **The S3 client**: `boto3` (a large dependency, the lockfile lane), a
   small one, or a hand-signed SigV4 PUT/GET over `httpx`, which is
   already a dependency and enough for put, get and list.
5. **Who pushes `deploy/prod`**, and on what word: the owner by hand, or
   an agent on a word of its own, as "promote" is for dev.
6. **A domain**, or `fullpod.fly.dev`. `FULLPOD_PUBLIC_URL`, magic links,
   the Resend sender domain and Patreon's redirect and webhook URLs all
   hang off it, so it is cheaper to choose before the first link is
   mailed than after.
7. **What reaches the owner's phone when the box is down**: which outside
   check.
8. **The machine size prod starts at** — the measured shape, or one size
   up so the first full evening is not the first test.
9. **Patreon before or after launch**: it has never talked to Patreon
   (`patreon.md` "Known limits"); the first real link can be on the dev
   box.
10. For stage 2, when it comes: **the Postgres provider** (Fly Managed
    Postgres at the price `deploy-fly.md` §3 lists, or Neon / another
    outside Fly) and **the money ceiling** that makes "one bigger
    machine" stop being the answer.

## Open questions

- **Fly's snapshot schedule and retention** for the volume as created
  were not read off the box; whatever they are, they are not an off-host
  copy.
- **`fly-replay` was read from Fly's documentation, not run.** That a
  websocket upgrade replays, that `fly-force-instance-id` holds a
  machine up through the keepalive, and Fly's limit on a replayed
  request's body size (deck imports are the large POSTs, and they do not
  need replaying) all want proving on `fullpod-dev` with two machines
  before the design leans on them.
- **How often a running game's saved board is uploaded.** The board is
  rewritten on the volume as the game goes (`save-resume.md`
  "Snapshots"); each upload is that file again. Per board write, per
  turn, or per minute sets what a dead machine loses.
- **Whether Fly's managed Grafana can page.** If it can, the outside
  check may be the only thing needed beyond the app's own notices.
- **What a four-player game with LLM seats costs the box.** Not measured
  (model policy); `engine.md` infers it is less than a CPU seat. The cap
  is sized on CPU games.
- **Latency of the store a network away.** Every authenticated request
  reads the session and the user; on sqlite that is microseconds. Whether
  it needs a short in-process cache on Postgres is a measurement on the
  dev box, not a guess.
- **Regions.** One region is assumed throughout. A second region is this
  design plus a database that is far from one of them.
