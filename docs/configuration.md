# Configuration — every environment variable (2026-09-15)

Rule: an environment variable is for what is fixed at deploy time — keys,
paths, sizes. Anything an operator flips while the server runs is a
**feature flag** (`flags.py`, Admin page). Anything inferable is inferred:
LLM opponents exist iff a key is configured, Resend is used iff its key is
set, sign-in is always required, the engine always starts, an unspecified
opponent seat is always XMage's free AI.

Removed on 2026-09-15 (don't reintroduce): `FULLPOD_LLM`, `FULLPOD_AUTH`,
`FULLPOD_DEV_LOGIN`, `FULLPOD_MAINTENANCE`, `FULLPOD_MAIL`,
`FULLPOD_GAME_MODE` (+ the scripted demo game, now a test driver),
`FULLPOD_START_ENGINE`, `FULLPOD_WARM_POOL`, `FULLPOD_ORPHAN_SWEEP`,
`FULLPOD_DEFAULT_OPPONENT`, `FULLPOD_DATA_DIR`, `FULLPOD_DECKS_DIR`,
`FULLPOD_AI_DECKS_DIR`, `FULLPOD_GAMEPLAN_DIR`, `FULLPOD_USAGE_LOG`,
`FULLPOD_CLASSPATH_DIR`, `FULLPOD_ENGINE_DIR`; on 2026-09-16 (one-JVM engine): `FULLPOD_ENGINE`, `FULLPOD_SEAT_ROOT`, `FULLPOD_WARM_AI_BRIDGES`, `FULLPOD_JVM_HEAP_SERVER/_OBSERVER/_BRIDGE`; on 2026-12-09 (anyone signs up by confirmed email): `FULLPOD_ALLOWLIST`, and the `open_signin` flag.

## Required

| variable | meaning |
|---|---|
| `FULLPOD_OWNER_EMAIL` | the owner account; the server refuses to start without it. First sign-in: request a link, copy it from the log (without `FULLPOD_PUBLIC_URL` it is a path: open it on the server's own address, e.g. `http://localhost:8484/auth/verify?token=…`). |

## Keys (presence switches the feature on)

| variable | effect when set |
|---|---|
| `ANTHROPIC_API_KEY` | LLM opponents, deck generation, gameplans through Anthropic (`llm-providers.md`). Env wins; `""` forces off; unset falls back to `.env` at the repo root on a dev box. |
| `OPENROUTER_API_KEY` | the same through OpenRouter. Keys initialize providers; the `llm_provider` flag (Admin page: `none` / `anthropic` / `openrouter`) says which configured one model calls go through, or none (`llm-providers.md` "Selection"). |
| `RESEND_API_KEY` | magic links are emailed through Resend instead of couriered from the log/Admin page. `FULLPOD_MAIL_FROM` sets the from-address; it must be on a domain verified in that Resend account (we share grimoire's key and its verified `blastedstudios.com`, sending as `Full Pod <login@blastedstudios.com>`). |
| `FULLPOD_MAIL_DAILY_CAP` | at most this many emails — sign-in links and notices alike — in any 24 hours (default 50, under Resend's free 100 a day; 0 = no cap). Past it a link request answers `limited` and a notice is dropped; mail to the owner is never held (`soft-launch-auth.md` "Sign-in under attack"). |
| `FULLPOD_SECRET` | HMAC secret for cookies/tokens. Unset on a SQLite store, it is generated into `$FULLPOD_HOME/secret`; **required to start when `FULLPOD_DB_URL` is a network store** (Postgres), since a key on one machine's disk would sign everyone out on a restore or a second machine (`soft-launch-auth.md` "Identity model"). |

## Paths and storage

| variable | default | notes |
|---|---|---|
| `FULLPOD_HOME` | `~/.fullpod` | the one root for everything persisted (games, decks, gameplans, ai-decks, classpath cache, engine dir, usage ledger, secret); `games/` is running games plus a cache of the bucket's |
| `FULLPOD_DB_URL` | `sqlite:///$FULLPOD_HOME/fullpod.sqlite3` | the document store; a `postgresql://` URL puts it on Postgres (the `postgres` extra, which the image and `make setup` install; `production.md` step 1) and needs `FULLPOD_SECRET` set. `python -m fullpod_server.dbtool copy --to <url>` moves a sqlite home's rows into an empty one |
| `FULLPOD_TEST_PG_URL` | unset | tests only: a Postgres database `test_storage.py` may empty and run the store's conformance, retry and copy tests against. CI's server job always sets it (a service container); locally, `podman run -d --rm -p 5432:5432 -e POSTGRES_PASSWORD=pw docker.io/library/postgres:18` and `postgresql://postgres:pw@localhost:5432/postgres` |
| `BUCKET_NAME` | unset | the S3-compatible bucket every game and the nightly store dump go to (`production.md` step 5, `server/src/fullpod_server/blobs.py`), through `boto3` with the standard `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3` (unset = AWS itself) and `AWS_REGION` — what a provider's bucket sets on an app (Tigris on Fly: `fly storage create`). Unset: the directory below stands in for it |
| `FULLPOD_BLOB_DIR` | `$FULLPOD_HOME/bucket` | the bucket as a directory, one file per object, when `BUCKET_NAME` is unset: tests (each gets its own), a dev box, any box without a bucket |
| `FULLPOD_CACHE_DAYS` / `FULLPOD_CACHE_MB` | 7 / 2048 | the local game cache's retention: a finished game whose bucket copy is current is evicted from `$FULLPOD_HOME/games` this many days after it was last read, and then oldest-read first while those games total more than this; running and parked games never are (`production.md` step 5) |
| `FULLPOD_BACKUP_INTERVAL_S` | 60 | how often the ops loop looks for stopped games whose bucket copy is behind their row, and uploads them (two at a time); the look reads the games index only after a row changed, or every ten minutes (`app-health.md` \"Watchdog and ops loop\") |
| `FULLPOD_STORE_DUMP_HOUR` / `FULLPOD_STORE_DUMPS_KEEP` | 3 / 14 | the nightly dump of the document store to `store/<date>.jsonl.zst` in the bucket: the UTC hour from which the day's goes out (empty disables), and how many are kept (`dbtool dump`, `dbtool restore`) |
| `FULLPOD_MAGE_ROOT` | `<repo>/engine/mage` | the engine checkout (narfman0/mage, branch `fullpod`, pinned by `engine/mage.pin`; the image sets it) |
| `FULLPOD_GOLDENS_MAGE_ROOT` | `<repo>/engine/mage` | the built engine the golden games replay on (`engine.md` "Golden games") — not `FULLPOD_MAGE_ROOT`, which the test suite points at a fixture tree; set it in a worktree that shares the main checkout's build |
| `FULLPOD_GOLDENS` | unset | `require`: the golden games fail instead of skipping when no engine is built (`make goldens`) |
| `FULLPOD_SEAT_M2` | `~/.m2-fullpod-engine/repository` | the Maven repo the engine was built into (`/opt/m2` in the image) |
| `FULLPOD_ENGINE_REMOTE` | `git@github.com:narfman0/mage.git` | where `make engine` clones the fork from. SSH on a dev box, which pushes back; CI sets the HTTPS URL because a runner has no key and never pushes (`engine-fork.md` "Building") |
| `FULLPOD_JVM_HEAP_SEAT` | `2048m` | heap ceiling of the engine JVM (the number to plan a box around: the heap grows into it under the CPU player's simulations) |
| `FULLPOD_MAVEN_BIN` | `<repo>/tools/maven/bin` | only needed to build the classpath cache |
| `FULLPOD_CARDS_BULK` | `$FULLPOD_HOME/default-cards.jsonl` | Scryfall `default_cards` bulk (`make data` downloads it); read-only input, build-time only |
| `FULLPOD_FLAVOR_NAMES` | `$FULLPOD_HOME/flavor-names.json` | flavor-name aliases (`preprocess.py`); read-only input |
| `FULLPOD_CARD_DB` | `$FULLPOD_HOME/cards.sqlite3` | card index; the image seeds it read-only |
| `FULLPOD_XMAGE_CARDS` | `$FULLPOD_HOME/xmage-cards.txt` | engine-implemented card list; seeded likewise |
| `FULLPOD_MTGJSON_CACHE` | `$FULLPOD_HOME/mtgjson` | where `precon_sync` keeps MTGJSON's deck files (dev only; `decks.md` "Precons") |
| `FULLPOD_IMPORT_DECKS` | `~/workspace/mtg/decks` | dev-box decklists auto-imported at startup |
| `FULLPOD_PUBLIC_URL` | request host (never for a sign-in link) | magic links are built from it; must track the app name on Fly. **Required to start when `RESEND_API_KEY` is set**: an emailed link is never built from the request's `Host` header (anyone can send that one); a box that couriers links from the log/Admin page may leave it unset, and then each link is a path the Admin page makes whole on its own address. An https value also switches on the keepalive (next row) and makes the session cookie `Secure` (behind Fly's proxy the request itself reads `http`) |
| `FULLPOD_KEEPALIVE_URL` | `wss://<FULLPOD_PUBLIC_URL host>/ws/keepalive` when that URL is https, else off | the websocket the app holds open to its own box through the proxy while a game runs, so autostop leaves it alone (`deploy-fly.md` "Idle → $0"); set empty to switch it off |
| `FULLPOD_KEEPALIVE_GRACE_S` | 180 | how long the box stays held after the last game ends — the rematch starts on a warm engine |

## Sizing and timing

| variable | default |
|---|---|
| `FULLPOD_DISCONNECT_GRACE_S` | 90 — a dropped table seat auto-passes after this |
| `FULLPOD_IDLE_SEAT_S` | 300 — a connected seat's unanswered decision is "taking a while" after this and the host may Skip it — the server refuses a Skip before then (`multiplayer-pods.md`); the browser check runs with 2 |
| `FULLPOD_ABANDON_S` / `FULLPOD_ABANDON_SOLO_S` | 600 / 600 — park (or, when it can't be resumed, end) a game this long after its last human socket closed; a solo game that can't be parked waits instead (`game-runtime.md` Lifecycle). Solo was 3600 until 2026-10-01 (#25) |
| `FULLPOD_STUCK_S` | 300 — a running game quiet this long with no human decision pending is flagged stuck (`app-health.md`) |
| `FULLPOD_MAX_GAMES` | 3 — games the box runs at once; a start past it is a 503 (`game-runtime.md` "A full box"); 0 = no cap. Size it with `FULLPOD_JVM_HEAP_SEAT` |
| `FULLPOD_USER_MAX_GAMES` / `FULLPOD_USER_GAMES_PER_HOUR` | 2 / 12 — one person's games at once, and new games an hour; past either is a 429 (`soft-launch-auth.md` Enforcement); 0 = no limit, the owner is exempt |
| `FULLPOD_USER_GENERATIONS_PER_HOUR` | 10 — one person's own model calls an hour, per kind (a gameplan, a strengthen pass, a game review), counted on a cache miss only; past it is a 429 (`credits.md` "How often"); 0 = no limit, the owner is exempt |
| `FULLPOD_OPS_INTERVAL_S` | 5 — watchdog / stuck detector / digest cadence |

## Observability (`app-health.md`)

| variable | default |
|---|---|
| `FULLPOD_LOG_FORMAT` | `json` — one JSON line per record on stdout; `text` for a terminal |
| `FULLPOD_DIGEST_HOUR` | 8 — UTC hour after which the daily digest goes out, on days something broke (empty disables; `app-health.md` "Daily digest") |
| `FULLPOD_GIT_SHA` | set by the image build (`deploy.sh` → `--build-arg GIT_SHA`); `/api/status.version.sha`, "dev" from a checkout. A `-dirty` suffix (built from an unclean tree) is reported as `version.dirty` |
| `FULLPOD_REPORT_KEEP_DAYS` | 90 — closed problem reports (fixed / not a bug / duplicate) are deleted this many days after their last change (0 = keep) |
| `FULLPOD_REPORT_WEBHOOK` | unset — POST `{report_id, state, game_id}` here on every report state change (a consumer that wants events instead of polling) |
| `FULLPOD_METRICS_PORT` | unset — the port `GET /metrics` (Prometheus text) listens on; 9091 on Fly, scraped by `[metrics]` (`app-health.md` "Saturation") |
| `FULLPOD_SENTRY_DSN` | unset — unhandled exceptions and logged errors to Sentry (`app-health.md` "Sentry") |

## Money and access

| variable | default |
|---|---|
| `FULLPOD_DAILY_BUDGET_USD` | global hard cap; new LLM games/generation 402 past it |
| `FULLPOD_USER_DAILY_BUDGET_USD` / `FULLPOD_USER_MONTHLY_BUDGET_USD` | 2 / 20 per pro user, the safety net over the balance; owner uncapped |
| `FULLPOD_MONTHLY_CREDIT_USD` / `FULLPOD_SUPPORTER_MONTHLY_CREDIT_USD` / `FULLPOD_SIGNUP_CREDIT_USD` | 5 / 1 / 0 — the standing grants a pro account, a supporter and a new account get (`docs/credits.md`, `docs/plans.md`) |
| `FULLPOD_PATREON_CLIENT_ID` / `FULLPOD_PATREON_CLIENT_SECRET` | unset — both set switches Patreon linking on (`docs/patreon.md`) |
| `FULLPOD_PATREON_WEBHOOK_SECRET` | unset — the secret Patreon signs `members:*` webhooks with; without it every webhook is refused |
| `FULLPOD_PATREON_URL` | unset — the campaign page the plans sheet links to |
| `FULLPOD_PATREON_SUPPORTER_CENTS` / `FULLPOD_PATREON_PRO_CENTS` | 400 / 1000 — the smallest monthly pledge worth each plan, and the price the sheet shows |
| `FULLPOD_CREDIT_MARKUP` | 1.0 — what we charge per dollar of API spend |
| `FULLPOD_CREDIT_OVERRUN_MULTIPLE` | 3 — how far past its reservation a game runs on an empty balance before its pilots go to autopilot |
| `FULLPOD_PILOT_MODEL` / `FULLPOD_GAMEPLAN_MODEL` / `FULLPOD_DRAFT_MODEL` / `FULLPOD_REVIEW_MODEL` | the model per tier, in the active provider's namespace (Anthropic: Haiku / Sonnet / Opus / Sonnet — cheap per decision, stronger where the call is one-time and cached; OpenRouter: DeepSeek Flash per decision and for the review; `docs/llm-providers.md`) |

## Feature flags (Admin page, not env)

`maintenance`, `llm_provider`, `llm_owner_only`, `ads` (`plans.md`) — see
`soft-launch-auth.md` § Feature flags.
