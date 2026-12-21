# Deploying Full Pod to Fly.io — investigation (2026-09-15)

Scope: what a hosted Full Pod looks like, what it costs, and the 12-factor
work between here and `fly deploy`. Everything below was measured on the dev
box or read from Fly's current docs/pricing pages on 2026-09-15.

## 1. What we actually run (measured)

**Since 2026-09-16 the engine is one JVM** (`rearch.md` §10–11; the fork's
seat host, `seat_engine.py`): no XMage server, observer, bridges, warm pool
or Xvfb (`engine.md`). Measured on the dev box: app start → engine ready **5 s**; idle
RSS **0.9 GB** (894 MB JVM + 62 MB uvicorn); "Play" → first decision
**0.1–0.4 s**; the JVM's RSS grows into its heap ceiling under the CPU
player's simulations (+0.6 GB seen after three games), so size the box by
`FULLPOD_JVM_HEAP_SEAT` (1536m on a 4 GB machine) rather than by idle.
Disk: engine tree ~1 GB (`Mage.Sets/target/classes` 244 MB, `/opt/m2` ~200
MB); card DB 41 MB, built at image time. **Container** (podman, `--memory
4g --cpus 4`, `FULLPOD_JVM_HEAP_SEAT=1536m`): image **999 MB** (was 2.0 GB);
`run` → engine ready **5 s** (was 20 s); a CPU game to turn 6 in 1.2 s,
first decision 0.3 s; RSS 0.93 GB idle, 0.98 GB after the game (was 1.64
GB during one). The table below is the previous engine, kept as the
baseline. On Fly (dev, 2026-09-17): cold wake → first HTTP 200 in 4 s,
engine ready in **20 s** (was ~60 s); smoke first decision 1.1 s.

Resident memory of the idle warm pool right after boot (24-core dev box,
**before 2026-09-16**):

| process | `-Xmx` | RSS |
|---|---|---|
| XMage server (`mage.server.Main`) | 1024m | ~800 MB |
| warm observer (`ObserverMain`, Swing → needs a display) | 1536m | ~740 MB |
| warm human bridge + 2 warm AI bridges (`BridgeClient`) | 512m each | ~105 MB each |
| Xvfb | — | ~55 MB |
| uvicorn (2 procs) | — | ~105 MB |
| **idle total** | | **~2.1 GB** |

Each running game adds roughly **+1.2 GB**: the consumed warm observer is
replaced by a fresh one (so one observer per game + one warm), the bridges
it took are respawned, plus one `magebench.pilot` Python per LLM seat
(~100–150 MB). CPU seats add nothing. Heap ceilings sum to more than RSS
(`-Xmx` 1024 + 1536 + 3×512 = 4 GB for the idle pool alone), so on a small
machine the JVMs must be capped lower than today or the OOM killer decides
for us — tune `-Xmx` per process from an env (`FULLPOD_JVM_HEAP_*`).

Disk: XMage build tree 2.2 GB (of which `Mage.Sets/target` 244 MB and
`~/.m2` 501 MB are what the runtime needs); card index 29 MB; XMage's H2
card DBs 48 MB (server) + 4 MB per client module, generated on first boot;
game dirs ~3 MB each (157 MB for 54 games).

Time to first decision today: ~7 s with the warm pool (engine match start
~3.4 s is the floor). Cold: engine boot ~15 s + pool ~30 s. Expect JVM boot
to be 2–3× slower on Fly shared vCPUs — measure in the container with
`podman run --cpus 4 --memory 8g` before choosing a size.

**Container (measured 2026-09-15, podman, `--memory 8g --cpus 4`, no `ANTHROPIC_API_KEY`):**
image 2.0 GB; cold start → engine + pool ready in **20 s** (H2 card DB and
the card index are pre-built in the image); first board of a CPU game
9.8 s after "Start"; RSS during that game **1.64 GB**. `make image` /
`make image-run`.

**fullpod-dev on Fly (measured 2026-09-15, shared-cpu machine, iad):**
remote image build ≈ 7 min with warm layer cache; cold wake after
auto-stop → first HTTP 200 in **5 s** (lobby renders, pill says "Warming up
the engine…"), engine + pool ready **≈ 60 s** after the wake. Before the
engine boot was moved off uvicorn's startup path the same wake was 45 s of
502s. Engine boot stays ~4× slower than the dev box.

## 2. Design

**One machine, one image, one volume.** The split into `web` + `engine`
services in the original proposal is premature: `web` is a few MB of RSS
and the websocket is the only thing that must stay on the same host as the
game's engine anyway. Run uvicorn + the engine JVM in a single Fly
Machine (one process group), mount a volume at `/data` (= `FULLPOD_HOME`),
and scale by adding regions/machines later if a friends group ever needs
it. Everything user-facing goes through uvicorn on `:8484`; the engine's
socket binds `127.0.0.1` and is never exposed.

**The document store is on Neon, the games on the volume.** Accounts,
sessions, decks, gameplans, reports, the games index and the usage and
credits logs are Postgres on Neon's free plan (`FULLPOD_DB_URL`, since
2026-10-06; `production.md` step 1) — not Fly Managed Postgres, whose
smallest plan is $38/mo, more than the compute. The game directories
(streams, engine records, saved boards) are in Tigris (`production.md`
steps 5–6): a running game is checkpointed there every turn, a stopped or
parked one is uploaded, and `FULLPOD_HOME` is a cache of it. `fly.toml`
(prod) still mounts a volume at `/data`; `fullpod-dev` has had none since
2026-10-06 (#82) — its `/data` is a directory on the machine's root disk,
emptied whenever Fly replaces the machine, and the first read of an older
game there is a fetch from the bucket. With no volume the machine is no
longer pinned to one host.

**Build-time assets, runtime nothing to fetch:** card index built from the
Scryfall oracle bulk file at image build; XMage classes + the dependency
jars + precomputed classpath files copied in; XMage H2 card DBs pre-warmed
by booting the server once during the build so the first boot in prod is
seconds, not a minute of card-DB import. Card images stay Scryfall
hotlinks at runtime (legal posture unchanged; add the Scryfall attribution
line to the lobby footer).

**Machine size:** shared-cpu-4x with 8 GB (Fly allows up to 2 GB × shared
CPU count) = idle pool + ~4 concurrent games. A 4 GB shared-cpu-2x fits the
idle pool + 1 game with heaps capped and is the cheapest thing that works.
*Since the one-JVM engine* (owner decision, 2026-09-18): **shared-cpu-4x
with 4 GB and `FULLPOD_JVM_HEAP_SEAT=1536m`** — the shape the container
test above measured (0.93 GB idle, 0.98 GB after a CPU game). The 8 GB /
3 GB dev box was sized for five JVMs; it also hit Fly's "insufficient
memory available … on the current host" on a rolling update that day
(the re-run went through), which a 4 GB reservation makes less likely.
The four shared vCPUs stay: JVM boot and the CPU player's simulations
are what the shared cores are for.

## 3. Cost (Fly list prices, 2026-09-15)

| item | price |
|---|---|
| shared-cpu-2x, 4 GB, always on | $4.04 + 3.5 GB × $5 ≈ **$21.5/mo** |
| shared-cpu-4x, 8 GB, always on | $8.08 + 7 GB × $5 ≈ **$43/mo** |
| same machine stopped | rootfs ~2 GB × $0.15 ≈ $0.30/mo |
| 10 GB volume | $1.50/mo (snapshots: first 10 GB free) |
| egress | $0.02–0.12/GB — negligible (client 160 kB, images are hotlinks) |
| TLS cert for a custom hostname | free (first 10) |
| Tigris (replay backups, optional) | usage-billed, pennies at our volume |
| Managed Postgres | $38/mo — **not using** |

**Billing is per second of started time at the provisioned size**, so with
auto-stop the real number is running-hours × size: 45 h/month of evening
play on the 8 GB machine ≈ $2.66 (+ $1.80 volume/rootfs) — see
`hosting-options.md` for the full friends-group model and the GCP
comparison. The engine JVM's heap ceiling (`FULLPOD_JVM_HEAP_SEAT`) is
what sets the size you pick.

Compute is the small number. A weekend of play at 4 Haiku pilots/table is
still dominated by API spend (today's ledger: ~$3.5/day of heavy dev use
with a 90% cache hit rate), which per-user budgets bound.

**Idle → $0:** `auto_stop_machines = "stop"` with `min_machines_running =
0` stops the machine when the proxy sees no connections for a few minutes;
`auto_start_machines = true` boots it on the next request. Cost of that:
the first game after idle waits for engine + pool (~45 s today, likely
60–90 s on shared CPU) — show "Warming up the engine…" in the lobby from
`/api/status`. `"suspend"` would keep the pool in memory and resume in
seconds, but Fly documents size limits for suspendable machines; try it,
fall back to `"stop"` (tried the question, 2026-09-20: Fly caps suspendable
machines at 2 GiB and falls back to stop above it, so on a 4 GB box it is
`"stop"`). `kill_timeout = 60` (default 5 s) so the lifespan shutdown can
park games and kill the JVM process groups cleanly.

**The keepalive (2026-09-20).** The proxy stops the machine whenever it
sees zero connections, and the board's websocket is not something to lean
on for that: a phone going dark mid-game took the box down on 2026-09-16
and again on 2026-09-19 (38 turns into a free-practice game, which a
restart can never park — `docs/game-runtime.md`). So while any game is
running, the server holds a websocket open to its own public host
(`wss://<FULLPOD_PUBLIC_URL host>/ws/keepalive`, `keepalive.py`): out to
the edge and back in through the proxy, which counts it as load. The ops
loop opens it on the first running game and closes it three minutes after
the last ends (`FULLPOD_KEEPALIVE_GRACE_S`: a rematch starts on a warm
engine; a game starting inside the grace keeps it held), so an idle box
still stops to $0 a few minutes later; a dropped connection is redialed on
a short ladder while games run. "Running" is the game's own driver task
being alive — a game ends it by finishing, by Leave/abort, or by being
parked — and has nothing to do with whether anyone is connected: a closed
tab keeps a game running until the abandon timers (`game-runtime.md`) or,
for a solo game against the CPU with no saved board yet, indefinitely, which is the point. Since
every game keeps a saved board and a solo game parks 10 minutes after its
last socket closes (2026-10-01, [#25](https://github.com/narfman0/fullpod/issues/25)),
a dark phone holds the box up for those minutes, not an hour. The keepalive
itself is unchanged and **still held while any game runs**: with parking
this cheap it could become optional (the box autostops, the price is the
cold boot on return), but that is the owner's call and not made. The route is gated by a secret the process minted
at boot (anything else is closed 4403), so nobody else can hold the box
up. `keepalive.held` / `keepalive.released` / `keepalive.dropped` are the
log lines; on by itself when `FULLPOD_PUBLIC_URL` is https, off for `make
server` and tests, `FULLPOD_KEEPALIVE_URL` overrides (`configuration.md`).
Tests: `tests/test_keepalive.py`.

## 4. The image (multi-stage; local parity with podman, which is on the dev box)

As built (2026-09-17; the 2026-09-15 plan built the previous engine —
mage-bench, Xvfb, a second Python venv — and is gone with it):

1. `web` — `node:22-alpine`: `npm ci && npm run build` → `web/dist`.
2. `engine` — `maven:3.9-eclipse-temurin-25`: clone `narfman0/mage` at
   `engine/mage.pin` (`--build-arg MAGE_PIN=` overrides), `mvn install -pl
   Mage.Player.Seat -am` with javac forked out of the Maven JVM (compiling
   `Mage.Sets` in-process ran the remote builder's heap out; ~6 min cold,
   `~/.m2` as a cache mount) and given an explicit heap,
   `-Dmaven.compiler.maxmem=1536m` (below), the runtime classpath into
   `Mage.Player.Seat/target/classpath.txt`, only the jars it names copied
   to `/opt/m2` (reactor jars are swapped for `target/classes` at
   runtime, so the 62 MB `mage-sets.jar` stays out), and the card DB built
   once with `SeatHost --scan-only`. `engine-slim` drops sources, jars,
   tests and the client modules.
3. `oracle` — not a stage of ours at all since 2026-09-18 but `FROM
   ghcr.io/narfman0/fullpod-oracle:latest`, the card data image
   (`docs/derived-data.md` "The data image").
4. runtime — `python:3.12-slim` + JRE 25, no X libs: the server venv
   (deps keyed on the lockfile, then our package), `server/data`
   (the bundled precons), the engine tree and `/opt/m2`, the derived data
   (implemented-card list from the fork's sources, flavor names, the card
   index) bind-mounted off the earlier stages, the client bundle last.
   `FULLPOD_HOME=/data`, `FULLPOD_SEAT_M2=/opt/m2`, expose 8484.

Image: **999 MB** (was 2.0 GB); `run` → engine ready in 5 s.

**The forked javac's heap (2026-10-01).** Without `maxmem` the fork takes
the JVM default, a quarter of whatever memory the builder presents, and
that varies: the 2026-09-26 promotion (deploy-dev run 36242792943) ran it
out of heap on `Mage.Sets` twice, and a plain re-run passed six minutes
later. What `Mage.Sets` needs, measured on the dev box (JDK 25, the same
major as the image's `temurin-25`; G1 log per run, the module recompiled
from empty `target/classes`, 32,711 sources):

| `maxmem` | result | full GCs | live after a full GC |
|---|---|---|---|
| 512m | `OutOfMemoryError: Java heap space` in ~9 s | 67 | 508 MB of 512 |
| 768m | compiles, thrashing | 20 | ~580 MB |
| 1024m | compiles | 3 | ~600 MB |
| 1536m | compiles, no slower than unbounded | 4 | ~760–890 MB |
| 2048m | compiles | 1 | ~570 MB |
| unbounded (8 GB default on a 32 GB box) | compiles; heap grows to ~3.3 GB | 0 | — |

So the floor is between 512 and 768 MB, and the image asks for **1536m**:
twice the floor and ~1.7× the largest live set seen. The builder is Fly's
Depot builder, 8 CPU / 8 GB by Fly's own account (its "Builders" page
resizes it); 1536m for javac plus the Maven JVM's own default leaves room
even if a run presents half that, so an over-ask can't turn a heap error
into an OOM kill. What a given run presented is no longer a guess: the
step prints `MemTotal`/`MemAvailable` and the cgroup's `memory.max` before
Maven starts. `maxmem` is megabytes — `-Dmaven.compiler.maxmem=2g` is
silently ignored (the fork's heap grew past 3 GB under "1g"), so the value
keeps its `m`. Only a `--no-cache` build recompiles the card sets, so the
proof on the builder itself is `cold-build.yml` run by hand.

## 5. 12-factor audit — concrete changes

Config (all env, one root):
- Introduce `FULLPOD_HOME` (default `~/.fullpod`) and derive every store
  path from it; today each module hardcodes `Path.home() / ".fullpod" / …`
  (`app.py`, `decks.py`, `deck_gen.py`, `gameplan.py`, `printings.py`,
  `usage.py`, `card_data.py`, `xmage_cards.py`, the engine launcher).
  (Per-store `FULLPOD_*_DIR` overrides were later removed — `FULLPOD_HOME`
  is the only root; `docs/configuration.md`.)
- Drop dev-box defaults that leak into prod: `FULLPOD_CARDS_BULK` (was
  `FULLPOD_ORACLE_JSONL` → `~/workspace/mtg/oracle-cards.jsonl`; build-time
  only in prod),
  `FULLPOD_IMPORT_DECKS` (optional import dir), `FULLPOD_MAGE_ROOT` →
  the dev box's engine checkout (make it relative to the repo, or
  env), `FULLPOD_MAVEN_BIN`.
- `compute_classpath` must not need Maven at runtime: if
  `$FULLPOD_HOME/classpath/<module>.deps.txt` (or a file shipped in the
  image) exists, use it; only shell out to Maven when it doesn't.
- The Anthropic key comes from the environment (`ANTHROPIC_API_KEY` via
  `fly secrets`); the `.env` in `MAGE_ROOT` remains a dev convenience.
- JVM heap from env (`FULLPOD_JVM_HEAP_SEAT`).

Processes / lifecycle:
- Signals: uvicorn turns SIGINT/SIGTERM into the lifespan shutdown, which
  already aborts games and `killpg`s the JVM process groups. Needs
  `kill_timeout = 60` in `fly.toml` and a bounded shutdown (today it waits
  for every abort).
- Startup sweep of orphaned engine JVMs from a crashed previous server
  (also in the lifecycle task) — in a container this is moot after a
  restart but real after a uvicorn reload.

Observability:
- `GET /healthz` → liveness (200 unless the engine is down); `GET
  /api/status` (public) → `{engine: "ready"|"warming"|"down",
  games_running, version}` for the lobby banner and for Fly's `[checks]`.
- Logs: uvicorn to stdout (Fly captures); per-game logs stay on the volume
  under the game dir; a one-line structured `game.created` /
  `game.finished` / `usage` summary also to stdout for `fly logs`.
- Metrics we already have in the ledger: $/game; add
  time-to-first-decision to `game.created`'s successor event.

Data:
- Volume at `/data`; prune game dirs older than N days (env) or ship them
  to Tigris on `game.finished`; the AI-deck registry and gameplans are the
  only expensive-to-regenerate files — back up with volume snapshots.

Security (needed before any public URL):
- Auth from the soft-launch task; without it a public URL lets anyone spend
  the API budget. Rate-limit `POST /api/games`.
- Bind XMage to loopback; no other ports in `fly.toml` `[[services]]`.
- Websockets go through `[http_service]` as normal (Fly proxies WS);
  concurrency `type = "connections"`, `hard_limit` ≈ 100.

## 5b. Two Fly configs (2026-09-15)

`fly.toml` is prod (`fullpod`); `fly.dev.toml` is the dev box
(`fullpod-dev`). `make deploy` (= `./deploy.sh dev`) is the whole routine:
preflight (`fly auth whoami`, dirty-tree warning), `fly deploy -c fly.dev.toml
--remote-only --ha=false`, then poll `/healthz` until 200. `make deploy-prod`
asks first. The Dockerfile reads `engine/mage.pin` from the build
context, so a bare `fly deploy` ships the pinned engine too. Same machine
shape and checks — the differences are the volume (prod's `[[mounts]]`;
`fullpod-dev` has none, §2), `app`,
`min_machines_running` (1 on prod since 2026-10-03, #59: the first player
after an idle hour would wait 20–60 s on the engine boot, so prod is
always-on at ~$22/mo and only the dev box idles to $0),
`FULLPOD_PUBLIC_URL` (magic links are built from it, so it must track the app
name).

Sign-in shortcuts are no longer env vars: the owner flips the **Open sign-in**
feature flag on the Admin page (`docs/soft-launch-auth.md` § Feature flags).
It is persisted per app in the document store, so the dev box can keep it on
while prod never has it.

## 5c. Image build: layer order is the whole optimisation (2026-09-15)

The Dockerfile's step order is sorted by how often each input changes, so a
deploy only redoes what actually moved. Fastest-changing input goes last:

| input that changed | what rebuilds |
|---|---|
| `web/**` (most deploys) | the `web` stage + one small `COPY` |
| `server/src/**` | server venv (project only), prewarm, the engine-card list and the card index |
| `server/uv.lock` | + the dependency install |
| `engine/mage.pin` | + the Maven build and the engine tree |
| `ghcr.io/narfman0/fullpod-oracle:latest` moved (the oracle workflow published; weekly) | the seed copy and the card index (an axis of its own, not a superset of the rows above) |

The bug this replaced: `COPY --from=web /w/dist` sat *above* the prewarm and
`preprocess` steps, so a one-line TypeScript change re-imported the 30k-card
H2 database, re-downloaded ~200 MB of Scryfall bulk, rebuilt the
SQLite index, and pushed all of those fat layers to Fly's registry again —
that is what made a warm-cache remote build ≈ 7 min. The client bundle is now
the last thing copied in, and nothing above it reads it.

Three rules that keep it that way:

- **The client bundle is copied last.** Anything added after it must be
  metadata only (`ENV`, `EXPOSE`, `HEALTHCHECK`, `CMD`).
- **Nothing in the Dockerfile talks to Scryfall.** Card data arrives as an
  image: `FROM ghcr.io/narfman0/fullpod-oracle:latest AS oracle` — the
  `default_cards` bulk plus the two code-independent seeds (flavor names,
  token art), built by `Dockerfile.oracle` on the oracle workflow's weekly
  schedule (`docs/derived-data.md` "The data image"). The runtime stage
  `COPY --from=oracle /seed/`s the seeds and bind-mounts `/oracle` to build
  the card index, so the bulk never lands in a shipped layer. BuildKit
  (Depot — what a promotion actually builds on; `deploy-dev.yml` runs
  `fly deploy`, whose builder defaults to Depot's persistent per-org cache)
  re-resolves `latest` on every build, so a new snapshot is picked up by the
  next promotion and busts only those two layers. History, for why: until
  2026-09-18 the bulk was downloaded in a stage keyed on an `ORACLE_REFRESH`
  build arg and the two seeds walked ~22 pages of `/cards/search` below
  `COPY server/src` — on nearly every promotion, from a shared builder IP,
  with no retry — and two promotions in a row died on a 429 the day this
  changed. A deploy can no longer fail on Scryfall; a data build can, and
  that fails the oracle workflow alone.
- **Dependencies install before our own source.** `uv sync
  --no-install-project` is keyed on `uv.lock` alone; the second `uv sync`
  after `COPY server/src` installs only `fullpod-server`. Both use a
  `/root/.cache/uv` cache mount (hence `UV_LINK_MODE=copy` per command —
  keeping it off the base `ENV` line is deliberate, since changing that line
  would invalidate the multi-GB engine `COPY`s below it).

`prewarm` and the `preprocess` seeds genuinely import `fullpod_server`, so a
Python edit still rebuilds them; BuildKit cannot know that a change to
`game.py` does not affect `preprocess.py`. Narrowing that would mean copying
a hand-listed subset of `server/src`, which would go stale silently — not
worth it while the common case is a client edit.

Measured locally (podman, engine layers warm, 2026-09-15): a bundle-altering
TypeScript-only change rebuilds in **8 s** (36 of 37 steps cached); a full
runtime rebuild is 1 m 26 s. The image also dropped from **2.04 GB to
1.69 GB** — the `/root/.cache/uv` mount keeps uv's 352 MB wheel cache, which
the old build baked into a shipped layer, out of the image, so the registry
push and the cold pull on Fly both get smaller. The remote-builder time is
not re-measured yet; the ≈ 7 min in §1 is the figure from before this change.

## 6. Order of work

1. `FULLPOD_HOME` + path audit + classpath-without-Maven + `/healthz` +
   `/api/status` + bounded shutdown + orphan sweep (local, testable now).
2. `Dockerfile` + `fly.toml` + `.dockerignore`; build and run with podman
   locally (`--memory 8g --cpus 4`), play a CPU game end-to-end, record the
   time-to-first-decision.
3. Auth + allowlist + per-user budgets (soft-launch task) — must land
   before the URL is shared.
4. `fly launch` (needs the owner logged into `flyctl`), volume, secrets,
   first deploy on `<app>.fly.dev` (no domain purchase needed to start),
   auto-stop tuning, then a custom domain when there is one.

## 7. CI deploys: promotion from a `deploy/dev` branch (2026-09-16)

Pushing to `deploy/dev` deploys `fullpod-dev`; **main never auto-deploys**.
Several agents commit to main, and main being green is CI's claim — deciding
to ship is the owner's. Promotion is therefore an explicit act on a vetted
SHA — with one step first: draft the changelog entry for what this
promotion is about to ship (`docs/changelog.md`), review it, and commit it
to main, so the entry the box serves matches what's actually running.

Gathering that entry's raw material is the **`promote` skill**
(`.agents/skills/promote`): `git log origin/deploy/dev..origin/main` for
the user-facing commits, `client.py reports list --state in_progress` for
the reports this batch fixes (`fixed-on-main`, sha in the range), trimmed
to the 30-line cap, then `changelog draft`. Like `next`, it directs and
composes nothing: every call to a box is a CLI subcommand and the entry's
prose comes from the model inside `draft`. The commit and push below are
the agent's when the owner says "promote" — the word, in their own
message, for that one promotion (owner decision, 2026-10-01; until then
an agent stopped at a drafted entry and the owner pushed). Anything short
of the word still gets the drafted entry and no push.

```sh
git add CHANGELOG.md && git commit -m "changelog: <date> promotion (<sha>)"
git push origin main:deploy/dev       # or: git push origin <sha>:deploy/dev
```

A single branch fast-forwarded to a chosen SHA is the whole mechanism; tags
and GitHub Environments are more ceremony than a one-person repo needs.

The name is deliberate. Not `release` — this is a testing box and prod is
deferred, so nothing here is released to anyone. Not `dev` — in git-flow that
is the *unstable* integration branch, which is exactly main's role here, so a
`dev` branch holding the vetted SHA would read backwards. `deploy/<target>`
says what pushing does and where it lands, and leaves `deploy/prod` free for
the same shape later.

`.github/workflows/deploy-dev.yml`:

- `on: push: branches: [deploy/dev]`, plus `workflow_dispatch` to re-run a
  promotion without moving the branch.
- `concurrency: deploy-dev` with `cancel-in-progress: false` — two
  promotions queue rather than race Fly's remote builder, and a deploy that
  is already updating machines is never cancelled mid-flight.
- Job `checks` calls `ci.yml` as a reusable workflow (`workflow_call`), so
  the promotion runs *the* CI definition rather than a copy of it.
- Job `deploy` runs `./deploy.sh dev -y` — the same script a by-hand deploy
  uses, so the two cannot drift. It polls `/healthz` and fails the job if
  the box never comes back (§5b).
- Preflight: the engine pin must be an ancestor of `fullpod` on the fork
  (`gh api repos/narfman0/mage/compare/fullpod...<pin>`, accepting
  `identical`/`behind`). The Dockerfile clones the fork at that pin, so an
  unpushed pin is lost work (AGENTS.md) — better to fail in seconds than
  after ten minutes of remote build.

Two accommodations in `deploy.sh` make it usable from CI, both harmless
locally: it resolves the CLI as `fly` *or* `flyctl` (setup-flyctl installs
only the latter), and it skips `fly auth whoami` when `FLY_API_TOKEN` is set
— an app-scoped deploy token authenticates every command the script runs but
is not a user, so `whoami` rejects it.

Secret: `FLY_API_TOKEN`, an app-scoped deploy token, never a personal token:

```sh
fly tokens create deploy -a fullpod-dev -n "github-actions deploy-dev" -x 8760h \
  | gh secret set FLY_API_TOKEN --repo narfman0/fullpod
```

Prod stays out of this while "no prod deploy yet" holds (`AGENTS.md`). When it
lifts, the same workflow shape applies but explicit only — a `v*` tag or a
`workflow_dispatch` gated on an Environment approval.

## 8. What is on the box (2026-09-16)

`deploy.sh` passes `--build-arg GIT_SHA=<commit>` (`-dirty` appended when
the working tree wasn't clean — a by-hand deploy of uncommitted work says
so forever); the Dockerfile's last layer sets `FULLPOD_GIT_SHA` from it, so
the stamp never invalidates a cached layer above. `GET /api/status`
returns `version: {sha, dirty, engine_pin}` ("dev" for a checkout), and the
Admin Health panel's "Now" heading shows them. This is what the feedback queue's
consumer needs to tell whether its fix is deployed, and what makes a
promotion checkable from outside — one reader, no sign-in:
`python -m fullpod_server.client --base https://fullpod-dev.fly.dev status`
(`docs/app-health.md` "Working it").
`version.data` adds each seeded artifact's manifest (`derived-data.md`
Staleness), so "how old is the card index on the box" is the same call.

The dirty half of the stamp is a **field, not a suffix** (`services.py`
`version_stamp`, 2026-09-19): the server lifts `-dirty` off into
`version.dirty` and leaves `sha` a commit. Both halves were otherwise lost
where they mattered — the Health heading shortens the sha to 12 characters,
which cut the suffix off exactly where the warning was meant to be read,
and `client.py`'s `deployed` asks git whether a fix is an ancestor of the
box's commit, which no ref ending in `-dirty` can answer. Now the heading
reads `build a1b2c3d4e5f6 dirty` with the word in the bad colour, and a box
that is no commit at all cannot look like one.

The first stamped deploy answered `engine_pin: "unknown"`: the final image
copied the slim engine checkout (no `.git`) but never the pin file,
so every game recorded on Fly since the pin existed carried `unknown` — the
value a resume compares against. The pin is now copied next to the checkout.
Exactly the class of drift the stamp is for.

## 9. A promotion proves a game starts (2026-09-16)

`deploy-dev.yml` no longer stops at `/healthz`. After the deploy it installs
the server package and runs `client.py --base https://fullpod-dev.fly.dev
smoke --turns 3` with `FULLPOD_SMOKE_TOKEN` — a personal access token
stored as a repo secret; since 2026-09-17 it is the `ci@fullpod.local`
friend account's, not the owner's, and the run passes `--private`
(`multiplayer-pods.md` "Visibility") — then prints what is on the box
(`client.py status`, §10). The smoke
is a CPU game (no LLM seat, free) played to turn 3 over the websocket with
the token, aborted afterwards; private, it shows in no History but the
token's account's (`multiplayer-pods.md` "Visibility"). It covers what health can't: the
engine booting in the container, a game created, decisions flowing. A
failing smoke fails the job but the deploy has already happened — the
signal is "don't trust this box", not a rollback. `setup-flyctl` is pinned
to the commit of its `1.6` tag, since a tag can be moved and this step
holds the Fly token.

Card data refreshes on its own schedule (the oracle workflow, weekly —
`docs/derived-data.md`), and its age is on `/api/status` and the Admin
Health heading (§8). The cold build that closes the rest of that drift list
is §11.

## 10. A promotion parks live games (2026-09-19)

A deploy replaces the machine, so until now it ended every game on it. The
shutdown now parks what it can (`docs/game-runtime.md` "A promotion parks
live games"): each board hears "Server update in progress — the game picks
up where it left off", the game is paused rather than aborted, and when the
new box is up the board posts its own `resume` and follows the replay. The
cost of a promotion to someone mid-game is a minute of "waiting for the
server to come back", not a lost game.

An **engine pin move** costs more, and since 2026-10-01
([#21](https://github.com/narfman0/fullpod/issues/21)) it costs only the
games that can't be replayed. A saved board is Java serialization against
the pin that wrote it, so across a pin the resume replays the record
instead, and the replay checks every answer and log line as it goes: a game
the new engine plays the same way plays on, and one it doesn't parks
read-only (`diverged`, `docs/save-resume.md` "Across an engine pin"). What
can't cross is a game whose board is its only route — one with an XMage-AI
seat, or one already resumed from a board (its record starts mid-game) —
which ends (`engine_changed`). `/api/status.games_pin_bound` counts those
among the running games. So `deploy-dev.yml` looks before it leaps — after the pin-is-on-the-fork
preflight and before `deploy.sh`. It looks through the CLI, not a curl
(AGENTS.md: maintenance is CLI tools), which is why the server package is
installed before the box is asked anything rather than after the deploy:

```
uv run python -m fullpod_server.client --base https://fullpod-dev.fly.dev status --json
   → games_running, engine_pin   (public: no sign-in, exit 3 = no answer)
```

`games_pin_bound` is new with #21; read from a box that predates it, the
client counts every running game, which is what a pin move meant there.

- Nobody playing, or the pin is unchanged: deploy (a `::notice::` line says
  how many games will be parked and resumed; `::warning::` is only for the
  pin-bound case below).
- The pin moves and every running game can be replayed
  (`games_pin_bound` is 0): deploy, with a notice saying how many games
  will be replayed on the new engine. LLM games and tables ride the park
  like a code promotion.
- The pin moves and a pin-bound game is live: say how many and how many
  will be replayed, then `status --wait-quiet 900 --pin-move` — it polls
  every 30 s for up to 15 minutes until no pin-bound game is running (the
  replayable ones don't hold it up; without `--pin-move` the flag means
  what it always did, no game running at all) and exits 0 the moment it is. Every poll is a poll, the first one included: a
  poll that doesn't answer (a read timeout while the JVM is busy, say) is a
  blip, not an answer, and is asked again. Still playing at the deadline it
  exits 1 and the job fails with what is live on the box. Not one answer in
  the whole wait is exit 3, which the step reads as the case below — a
  notice, and the deploy goes ahead — and says so rather than "still
  running". The miss names its exception (`ReadTimeout`) when the
  exception's own text is empty. The
  answer to "do it anyway" is a `workflow_dispatch` re-run with
  `over_live_games` — a promotion from a branch push never ends someone's
  game silently.
- The box doesn't answer (asleep, or coming up): a notice, and the deploy
  goes ahead. Not knowing is not a reason to block a promotion.

Every game keeps a saved board on the volume (`docs/save-resume.md`
"Snapshots", "Every game"), which the new machine reattaches, so a code
promotion resumes a game from it; the park's `game.parked` says which board
it left (`saved`: seq, turn, size). The park also uploads each game to the
bucket inside its 20 s bound (`docs/production.md` step 6), so a machine
that comes up without the volume fetches the game at its resume; the
engine log's upload (#81) follows the JVM's stop with its own 10 s, and
the whole shutdown stays inside the 60 s `kill_timeout`. A park whose
upload the bound cut short says so in the log (`games.park_upload_late`)
and is finished by the next boot's ops loop. A free-practice game with no board yet
can't be resumed (`cpu_seat`: its moves aren't recorded) and a replay that
diverges parks the game read-only with the reason. Both are the resume
model's limits (`docs/save-resume.md`), not the deploy's.
The outgoing box knows only its own pin, not whether the next one moves
it, so a pin-bound game hears "the game picks up where it left off, unless
the update changes the game engine: then it ends here" — true either way —
and a replayable one the plain line, which is now true across a pin too
(`docs/game-runtime.md`).

## 11. A monthly cold build (2026-09-19)

Fly builds on a Depot builder whose layer cache is shared with every deploy:
the first promotion reused 31 layers and did ~4 s of real work. That is the
reason a promotion takes minutes instead of half an hour, and it is also why
a green promotion proves nothing about the stages nobody rebuilt — above all
the engine, where the Dockerfile clones our fork at `engine/mage.pin` and
builds it. A pin force-pushed away, a fork that moved, a Maven dependency
that vanished: none of that goes red until the cache is evicted, which is to
say during a deploy someone is waiting on.

So the image is built from zero once a month, on a quiet day, deploying
nothing: `.github/workflows/cold-build.yml` (the 1st at 04:17 UTC, or by
hand) runs `./deploy.sh dev --cold`, which is `fly deploy --remote-only
--build-only --no-cache`. `--build-only` means no release and no machine is
touched; the run shares the `deploy-dev` concurrency group so it never races
a promotion for the builder. The flag lives in `deploy.sh` rather than in
the workflow for the same reason the promotion has no steps of its own: the
build this proves has to be the build a promotion runs, or it proves the
wrong thing. It checks out `deploy/dev`, not `main`, for that reason and
one more: the step holds the Fly token and runs `deploy.sh`, the
Dockerfile's build and `engine/setup-engine.sh` from the tree, and on
`main` those could be an agent's commit that no review has promoted
(#129; the agent workflow refuses changes to them as well,
`docs/multi-agent.md`).

A failure is the whole point of the run — a red badge and a mail, a month
before the same failure would have met a promotion. Nothing rolls back and
nothing is stale afterwards: `latest` on the box is whatever the last
promotion released, untouched.

## 12. Browser checks on a runner (2026-09-19)

Two checks needed a real engine and a real browser, and CI had neither:
`server/tests/e2e/skip_in_browser.py` (the host's Skip, two Playwright
Firefox pages, eight assertions — `multiplayer-pods.md`) and `make smoke`,
which until now ran only *after* a promotion (§9), so an engine pin bump was
proven late — on the box, with someone waiting.

`.github/workflows/browser-checks.yml` runs both on a runner, on the engine
at `engine/mage.pin`. The question it settles is whether a runner can build
the engine at all, and the numbers say yes, comfortably:

| | |
|---|---|
| the fork's own CI, `mvn install -pl Mage.Player.Seat -am` + the harness | 2m20s + 2m22s (`seat.yml` on narfman0/mage, 2026-09-19) |
| `engine/setup-engine.sh` here — clone at the pin, that build, the classpath, the card DB | 3m59s (`engine-pin.yml`, 2026-09-17) |
| the whole job, engine and card data and two games | ~10 min |

So it is a workflow, not a by-hand gate. What keeps it from costing anything
on an ordinary push is the trigger: `engine/**`, `server/tests/e2e/**` and the
workflow itself, plus 05:43 UTC nightly and `workflow_dispatch` — never every
push. `ci.yml` stays the minute it is, and deliberately still builds no
engine.

Three things it does not reimplement:

- **The engine build is `make engine`**, the script a fresh dev box runs, for
  the reason the promotion has no steps of its own (§11): the build a check
  proves has to be the build a dev box gets. A runner has no SSH key, so it
  sets `FULLPOD_ENGINE_REMOTE` to the fork's HTTPS URL and the same script
  clones the public fork over it (`engine-fork.md` "Building"). Maven's
  third-party jars are cached keyed on the pin, as `engine-pin.yml` caches
  them; `org/mage` is what the build produces and stays out.
- **Card data comes off the data image**, never Scryfall: `docker cp` out of
  `ghcr.io/narfman0/fullpod-oracle:latest` (126 MB) puts the bulk and the two
  seeds in place, then `make data` derives the card index and the engine-card
  list and checks that every implemented card resolves — what the app image
  does, one derivation per artifact, and no shared runner IP meeting a 429
  (`derived-data.md`).
- **The client is `make web`**, the real bundle: the browser check drives the
  real app, not a fixture page.

The browser check spawns a server with a `FULLPOD_HOME` of its own, so the job
names every card-data artifact explicitly (`FULLPOD_CARD_DB`,
`FULLPOD_XMAGE_CARDS`, …) rather than leaving them to the home — the same set
the image's `ENV` block names, for the same reason. No API key is set:
every opponent is XMage's own AI, so the run is free. The browser check's
screenshots and the spawned server's log upload as an artifact when the run
fails, kept a week; the run summary names the pin and the card-data snapshot.

What turned it red for two weeks in November 2026, none of it the checks
themselves, and what each now is:

- **The artifact, on every run.** Uploaded on success too it was 20 MB a
  night, 76 artifacts and 1.5 GB by 2026-11-12, which is the account's
  storage; from then the upload step failed runs whose checks had passed
  (and the refresh workflow's log upload with them, `engine-refresh.md`).
  It uploads on failure only, and a failed upload no longer fails the run.
- **The runner image.** `ubuntu-latest` became 26.04 in mid-November and
  Playwright 1.58 has no Firefox for it ("does not support firefox on
  ubuntu26.04-x64"); 1.61 is the first that does. The dev dependency is
  the 1.65 line. It had been held at 1.58 because 1.63's Firefox build
  timed out downloading on the dev box; 1.65's (build 1572) downloads there
  in under half a minute.
- **The engine build's heap.** XMage 1.4.63 made Mage.Sets about 45,000
  classes, and Maven's default heap, a quarter of the runner's memory, ran
  out assembling its jar on one run of two. `engine/setup-engine.sh` sets
  `-Xmx4g` unless the caller set `MAVEN_OPTS`, and the build step prints
  the runner's memory. Not reproduced on the dev box at `-Xmx1750m`, so
  the number is a margin, not a measurement.

The limits are worth saying. This is one browser check, not a suite: the
other two that need no API key (`chat_in_browser.py`,
`spectate_in_browser.py`) and the two that need one (`resume.py`,
`resume_survey.py`) are still by-hand. Nothing here touches Fly — a red run
means "don't promote this pin", and the promotion's own smoke against the box
(§9) stays where it is, because a game on a runner is not a game on a 1.5 GB
heap in Virginia.

## 13. The engine's files come from the image on every boot (2026-10-06, #81)

The engine keeps nothing it needs on the volume (`production.md` step 3):
the card DB is the image's, copied over whatever an earlier boot left
(`seat_engine.seed_card_db`; a volume used to keep the first boot's DB
through every pin move), and the classpath file is rewritten from the
image's `target/classpath.txt` (`engine.md` "The engine's files").

What the copy costs, measured on the dev box (the checkout's DB, 51.7 MB,
five boots each):

| | per boot |
|---|---|
| same filesystem (btrfs, which clones the extents) | 3 ms |
| another filesystem (tmpfs → btrfs, a real copy) | 12–14 ms |
| tmpfs → tmpfs | 27–53 ms |
| a whole engine boot into a tmpfs home: `engine.card_db` / `engine.ready` | 0.021 s / `boot_s` 3.0 |

On `fullpod-dev` it is the image's overlay layer to the volume, a real
copy onto Fly's block device. The boot before the change is §1's
"engine ready in **20 s**" (2026-09-17). The boot after is not measured
yet: it comes after the next promotion, read off `fly logs` — the copy is
`engine.card_db` (`mb`, `seconds`), and `engine.ready` carries `boot_s`,
the whole engine boot with the copy in it, which the earlier number had to
be timed from the outside to get.
