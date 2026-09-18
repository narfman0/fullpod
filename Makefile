# Full Pod dev shortcuts. See README.md "Setup (fresh clone)".
HOST ?= 0.0.0.0
PORT ?= 8484
export PATH := $(HOME)/.local/bin:$(PATH)

.PHONY: setup web types server dev test lint fmt check smoke goldens engine data precons image image-run deploy deploy-prod

engine:           ## clone our XMage fork @ engine/mage.pin and build the seat host
	engine/setup-engine.sh

setup:            ## deps for server + web (engine build is separate, see README)
	cd server && uv sync
	cd web && npm install

# Derived data, none of it committed: the engine's implemented-card list (from
# the checkout), flavor-name aliases (~550 printings from Scryfall), the card
# index (from the oracle bulk at FULLPOD_ORACLE_JSONL), and token art (every
# Scryfall token print, by signature). Idempotent; add FORCE=--force to
# rebuild regardless. The image runs the same module.
data:             ## build the derived data artifacts into ~/.fullpod
	cd server && uv run python -m fullpod_server.preprocess $(FORCE)

web:              ## build the React client into web/dist (served by the server)
	cd web && npm run build

# The client's protocol types come from the server: every JSON route's return
# annotation (server/src/fullpod_server/shapes.py) is in the OpenAPI document,
# and openapi-typescript turns that into web/src/types/openapi.d.ts, which the
# hand-written files in web/src/types/ alias. Committed; CI fails if it is stale.
types:            ## regenerate web/src/types/openapi.d.ts from the server's OpenAPI document
	cd server && uv run python -m fullpod_server.openapi > ../web/openapi.json
	cd web && npx openapi-typescript openapi.json --default-non-nullable=false -o src/types/openapi.d.ts && rm openapi.json

test:
	cd server && uv run pytest -q

lint:             ## what CI runs: ruff lint + format check (see .github/workflows/ci.yml)
	cd server && uv run ruff check . && uv run ruff format --check .

fmt:              ## apply the formatting
	cd server && uv run ruff format . && uv run ruff check --fix .

check: lint test  ## everything the server job in CI checks

# End to end against a live engine (docs/api.md): a CPU game reaches turn 3
# with no error events. Spawns its own server on a free port (needs a built
# engine and FULLPOD_OWNER_EMAIL, like `make server`); SMOKE_BASE=http://host
# runs against one that is already up. Run it on every engine pin bump.
SMOKE_BASE ?=
smoke:
	cd server && uv run python -m fullpod_server.client smoke --turns 3 $(if $(SMOKE_BASE),--base $(SMOKE_BASE),--spawn)

# The precon registry from MTGJSON (docs/decks.md "Precons"): writes every
# clean published list into server/data/precons, prints the held-back ones.
# `make precons CHECK=--check` only re-validates the committed files (run it
# on an engine pin bump, then the sync). Needs the derived data (make data).
CHECK ?=
precons:
	cd server && uv run python -m fullpod_server.precon_sync $(CHECK)

# Pre-generate AI gameplans for all precons (one Haiku call per deck, cached
# in ~/.fullpod/gameplans; a game generates its own on a cache miss anyway).
gameplans:
	cd server && uv run python -m fullpod_server.gameplan data/precons/*.json

# Needs a built engine (README step 1) and FULLPOD_OWNER_EMAIL (your
# account; the first sign-in link is printed in the log). ANTHROPIC_API_KEY
# turns LLM opponents on; without it every opponent is XMage's free AI.
server: web
	cd server && uv run uvicorn fullpod_server.app:app --host $(HOST) --port $(PORT)

# Vite dev server with HMR (also reachable on the LAN), proxying API to :8484.
dev:
	cd web && npm run dev -- --host

# Container image (podman; docker works the same). Cold build ≈ 15–25 min
# (XMage maven build + Scryfall bulk download). Rebuilds are cheap because the
# Dockerfile is ordered by how often each input changes — a client-only change
# rebuilds the web stage and nothing else (docs/deploy-fly.md §5c). Every
# Scryfall fetch (the oracle bulk, the flavor-name and token-art seeds) is a
# stage of its own that is never re-fetched on its own; pass
# ORACLE_REFRESH=<anything new> to pull fresher card data.
# `make image-run` plays on http://localhost:8484 with LLM off and a persistent
# named volume for /data.
IMAGE ?= localhost/fullpod:dev
ORACLE_REFRESH ?=
image:
	podman build $(if $(ORACLE_REFRESH),--build-arg ORACLE_REFRESH=$(ORACLE_REFRESH),) -t $(IMAGE) .

image-run:
	podman run --rm -it -p 8484:8484 -v fullpod-data:/data --memory 8g --cpus 4 -e FULLPOD_OWNER_EMAIL $(IMAGE)

# Deploy to Fly (remote build, then wait for /healthz). `deploy` is the dev
# box (fly.dev.toml); prod is explicit — "no prod deploy yet" is the decision
# in force (AGENTS.md). Needs `fly auth login` once. See ./deploy.sh --help.
deploy:
	./deploy.sh dev

deploy-prod:
	./deploy.sh prod

# Golden games (docs/engine.md "Golden games"): every record under
# server/tests/goldens replays through the engine's feeder on the built engine
# and must produce the same engine record. `make test` runs them too when
# engine/mage is built (CI has no engine and skips them); here a missing
# engine is a failure. Run it on every engine pin bump, next to smoke.
goldens:
	cd server && FULLPOD_GOLDENS=require uv run pytest -q tests/test_goldens.py
