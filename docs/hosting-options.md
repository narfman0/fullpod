# Hosting options: Fly auto-stop behaviour, practical monthly cost, GCP alternatives (2026-09-15)

> Written against the previous engine (a JVM pool + Xvfb, ~2 GB idle).
> The workload today is one JVM, 0.9 GB idle, 20 s cold wake
> (`engine.md`, `deploy-fly.md` §1); the cost model and the Fly behaviour
> below still apply, the sizes are smaller.
>
> **§3–4 are superseded by `production.md`** (2026-10-04): prod is
> provider-neutral (containers, Postgres, an S3-compatible bucket, routing
> in our code), and on GCP it is a Cloud Run front tier and Compute
> Engine game hosts, not one Cloud Run instance with `max-instances = 1`.
> The prices here are still the ones that document quotes.

Follow-up to `deploy-fly.md`. Answers three questions: how often Fly would
actually stop the machine, what a friends-group month really costs, and
what the GCP-native version (App Engine / Cloud Run + Cloud SQL Postgres)
would look like and cost.

## 1. Fly auto-stop: what happens in practice

- The proxy's stop loop runs "every few minutes" and stops a machine whose
  **load is 0** — with `concurrency.type = "connections"` load is the number
  of open TCP connections to the service, so an open game websocket keeps
  the machine up; plain lobby page loads do not (they're short requests).
  Fly documents the idle window only as "several minutes"; it is not
  configurable. Community reports put it around 5 minutes after the last
  request. Expect: leave the lobby → machine stops ~5–10 min later.
- Starting: the proxy starts a stopped machine on the next request and
  routes to it once the app is listening. uvicorn listens in ~1–2 s, so the
  lobby renders almost immediately; the engine + warm pool take longer in
  the background (45 s on the dev box; measure on shared vCPU). The lobby
  shows "warming up" from `/api/status` and the first game waits for it.
- `"suspend"` keeps a memory snapshot and resumes in seconds with the pool
  intact (best of both). Fly says resume "will attempt (but is not
  guaranteed)" to use the snapshot and lists caveats; try it, fall back to
  `"stop"`.
- Running cost is per second of *started* time. Billing does not care
  whether the JVMs inside are warm — the pool is a RAM-headroom question
  (≈ +1 GB), not a running-cost one. Keep it.

## 2. Practical monthly cost for a friends group

Assumptions: 4 evenings/week × 2.5 h ≈ 45 machine-hours/month including
idle tails; 8 GB shared-cpu-4x ($43.08/mo ⇒ $0.059/h); 10 GB volume.

| item | $/month |
|---|---|
| compute, 45 h running | 2.66 (4 GB machine: 1.33) |
| rootfs while stopped (~2 GB) | 0.30 |
| volume 10 GB | 1.50 |
| TLS, egress, snapshots (<10 GB) | ~0 |
| **hosting total** | **≈ $4.50** (always-on would be $43) |

API spend, from the ledger (Haiku pilots, 90% cache hit): **$0.11–0.64 per
game per LLM seat** (median ≈ $0.17; a long game ≈ 140 pilot calls),
gameplans $0.03–0.05 (Sonnet, cached per deck), Opus deck drafts $1–2
each (one-time). 12 games/week with one LLM seat ≈ $10–13/mo; 4-player
pods with three LLM seats ≈ 3×; CPU seats are free. So a realistic month is
**≈ $5 hosting + $10–40 of API**, and the per-user budgets in the
soft-launch design are what bound the second number.

## 3. GCP

The workload is a long-lived JVM engine + Xvfb + child processes + hour-long
websockets + files on disk. That disqualifies most of App Engine:

- **App Engine Standard**: managed language runtimes only (no JDK +
  Python + Xvfb in one instance, no arbitrary binaries), request-scoped
  instances. Not viable.
- **App Engine Flexible**: custom Docker runtimes and websockets are
  supported, but `min_num_instances` is ≥ 1 (default 2) — it never scales
  to zero, so it is a managed VM billed 24/7. Flex list price is roughly
  $0.05/vCPU-h + $0.007/GB-h (page didn't render for me; confirm in the
  calculator): 2 vCPU / 8 GB ≈ $115–120/month. Not viable on cost.
- **Compute Engine VM** (e2-standard-2, 2 vCPU/8 GB ≈ $49/mo on-demand,
  less with sustained-use): works exactly like the dev box, but GCP has no
  "start the VM on an incoming request" — scale-to-zero would need our own
  idle-poweroff plus a tiny always-on starter (Cloud Run function +
  Cloud Scheduler). Doable, clunky.
- **Cloud Run (gen2 execution environment)** is the GCP fit:
  - Any container; gen2 gives full Linux compatibility (Xvfb, JVMs, child
    processes). 2 vCPU is the minimum for 8 GiB; up to 32 GiB at 8 vCPU.
  - **Instance-based billing is required** (CPU always allocated); with
    request-based billing CPU is throttled between requests and the warm
    pool/JVMs freeze. An open websocket makes the instance "active" either
    way.
  - Scales to zero: an idle instance is kept at most **15 minutes** after
    the last request, then dies; the next request cold-starts it (image
    pull ~1 GB + engine warm-up; startup CPU boost helps).
  - `max-instances = 1`: games live in the instance's memory and the
    engine; a second instance would run its own engine, and websockets are
    only best-effort sticky. One instance is fine for a friends group;
    rolling deploys briefly overlap (games abort on deploy, as today).
  - Websockets are capped at **60 minutes** per connection → the client
    reconnects with `?since=` (already supported).
  - **No persistent local disk.** `/tmp` is in-memory (counts against the
    8 GiB); Cloud Storage FUSE mounts have no file locking, last-write-wins,
    and stage whole files in memory — unsuitable for SQLite/JSONL stores.
    This is exactly where Postgres comes in.
  - Price (Tier-1 region, instance-based; from memory — confirm in the
    calculator): ≈ $0.000018/vCPU-s and $0.000002/GiB-s ⇒ 2 vCPU/8 GiB ≈
    **$0.19/h**; free tier ≈ 240 000 vCPU-s + 450 000 GiB-s/month (≈ 33 h
    of 2 vCPU, ≈ 16 h of 8 GiB). 45 h/month ⇒ **≈ $3–4/month**. Same order
    as Fly.

### Cloud Postgres

- **Cloud SQL for PostgreSQL**: cheapest is the shared-core `db-f1-micro`
  (Enterprise edition, ≈ $0.0105/h ≈ **$7.70/mo** + SSD $0.17/GB-mo with a
  10 GB minimum ≈ $1.70) — explicitly "test and development only, not in
  the SLA", which is fine here. It runs 24/7 (no scale-to-zero; a stopped
  instance still bills storage). `db-g1-small` ≈ $25/mo. Cloud Run reaches
  it over the Cloud SQL connector/private IP.
- **Neon** (serverless Postgres, works from anywhere incl. Fly and Cloud
  Run): free plan = 0.5 GB storage, 100 compute-hours/month, suspends after
  5 min idle and resumes on the next query (~1 s). Paid is usage-based
  ($0.106/CU-h, $0.35/GB-mo). For our data volume (KBs of decks/users,
  MBs of ledger) the free plan lasts a long time.
- What goes in Postgres: users, sessions/tokens, allowlist, decks, AI-deck
  registry + gameplans, usage ledger, tables/pods, game index (the recent
  games rows). What does **not**: the per-game event streams and engine
  logs (append-heavy, MBs per game) → object storage (GCS on GCP, Tigris on
  Fly), buffered locally and flushed on `game.finished` (+ periodically so a
  crash keeps most of it), with the live game served from memory as today.

### Work delta vs the Fly plan

Fly with a volume needs no storage change. Cloud Run needs: a storage
interface for every store (`DeckStore`, `AIDeckStore`, gameplans,
`UsageLedger`, users/tables, game index) with a Postgres backend (asyncpg
or psycopg; SQLite backend for dev keeps the same interface), event
streams flushed to GCS, websocket reconnect at the 60-min cap, instance-
based billing + `max-instances=1` + gen2 + 2 vCPU/8 GiB in the service
config, Artifact Registry for the image, and Cloud SQL or Neon. Roughly
one extra "storage backends" milestone (a couple of days of autonomous
work) on top of the Fly path; everything else (Dockerfile, 12-factor,
auth, pods) is shared.

## 4. Recommendation

- If the goal is "friends can play next week": Fly, one machine + volume,
  auto-stop. ≈ $4.50/mo hosting; no storage rewrite.
- If the goal is "I want this on GCP with a real database": Cloud Run
  (gen2, instance-based, max 1, 2 vCPU/8 GiB) + Postgres (Cloud SQL
  `db-f1-micro` ≈ $9.40/mo, or Neon free) + GCS for game streams. ≈ $3–4/mo
  compute + $0–9.40 database. Costs the storage-backend milestone, and
  that milestone is also what makes multiplayer/multi-machine cleaner
  later.
- Either way the Dockerfile, 12-factor set, auth, and pods work is
  identical; the choice only changes the last milestone. Building the
  storage interface with a SQLite backend now (dev) and Postgres behind it
  keeps both doors open without committing to a provider.
