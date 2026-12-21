# Full Pod dev shortcuts. See README.md "Setup (fresh clone)".
HOST ?= 0.0.0.0
PORT ?= 8484
export PATH := $(HOME)/.local/bin:$(PATH)

.PHONY: setup web types server dev test lint fmt web-check check smoke load goldens golden engine data precons image image-run deploy deploy-prod

engine:           ## clone our XMage fork @ engine/mage.pin and build the seat host
	engine/setup-engine.sh

setup:            ## deps for server + web (engine build is separate, see README)
	cd server && uv sync --extra postgres
	cd web && npm install

# Derived data, none of it committed (docs/derived-data.md): Scryfall's
# default_cards bulk (the one upstream — two CDN requests, the only Scryfall
# API calls in the product), then the engine's implemented-card list (from the
# checkout), flavor-name aliases, the card index with every English printing,
# and token art (every token print, by signature) — the last three all out of
# the bulk. Then the one check that spans two of them: every card the engine
# implements resolves in the card index (the image build runs it too, and
# fails on a miss). Idempotent; add FORCE=--force to rebuild regardless
# (`bulk` then re-downloads too). The images run the same module.
data:             ## build the derived data artifacts into ~/.fullpod, then check their coverage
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

# CI's server job regenerates the types and fails on any diff; a route's
# docstring is part of the document, so a prose change to one goes stale too.
types-check:      ## fail if web/src/types/openapi.d.ts is stale (CI's check); `make types` fixes it
	cd web && { [ -d node_modules ] || npm ci; }
	cd server && uv run python -m fullpod_server.openapi > ../web/openapi.check.json
	cd web && npx openapi-typescript openapi.check.json --default-non-nullable=false -o openapi.check.d.ts >/dev/null; s=$$?; \
	  if [ $$s -eq 0 ] && ! cmp -s openapi.check.d.ts src/types/openapi.d.ts; then echo "web/src/types/openapi.d.ts is stale: run make types"; s=1; fi; \
	  rm -f openapi.check.json openapi.check.d.ts; exit $$s

test:
	cd server && uv run pytest -q

lint:             ## what CI runs: ruff lint + format check (see .github/workflows/ci.yml)
	cd server && uv run ruff check . && uv run ruff format --check .

fmt:              ## apply the formatting
	cd server && uv run ruff format . && uv run ruff check --fix .

# The client's half of CI's web job (docs/web-tests.md): the build, which is
# `tsc -b` over src/ and its tests, then the vitest run. A fresh worktree has
# no node_modules, so the first run installs them from the lockfile.
web-check:        ## build the client (type-check included) and run its tests
	cd web && { [ -d node_modules ] || npm ci; } && npm run build && npm run test

check: lint types-check test web-check  ## everything CI checks: the server job and the web job

# End to end against a live engine (docs/api.md): a CPU game reaches turn 3
# with no error events. Spawns its own server on a free port (needs a built
# engine and FULLPOD_OWNER_EMAIL, like `make server`); SMOKE_BASE=http://host
# runs against one that is already up. Run it on every engine pin bump.
SMOKE_BASE ?=
smoke:
	cd server && uv run python -m fullpod_server.client smoke --turns 3 $(if $(SMOKE_BASE),--base $(SMOKE_BASE),--spawn)

# N CPU games at once on a server it spawns (uncapped, own metrics port),
# and what the box did under them (docs/engine.md "Numbers under load").
# Needs what `make smoke` needs. `make load GAMES=4 TURNS=12`.
GAMES ?= 2
TURNS ?= 12
load:
	cd server && uv run python -m fullpod_server.load --games $(GAMES) --turns $(TURNS) --spawn

# The precon registry from MTGJSON (docs/decks.md "Precons"): writes every
# clean published list into server/data/precons, prints the held-back ones.
# `make precons CHECK=--check` only re-validates the committed files (run it
# on an engine pin bump, then the sync). Needs the derived data (make data).
CHECK ?=
precons:
	cd server && uv run python -m fullpod_server.precon_sync $(CHECK)

# The golden deck registry (docs/golden-decks.md): the curated opponents in
# server/data/golden. `make golden` re-validates every committed deck against
# the card data and the engine's card list — every card implemented, the
# bracket it claims, its game-changer budget, the gameplan reviewed against
# the list it ships with. Needs the derived data (make data); the half that
# doesn't is in `make check` (tests/test_golden_decks.py), which is what CI
# runs. Writing a new candidate is the same module without --check:
#   uv run python -m fullpod_server.deck_gen --commander "X" --bracket 3
golden:
	cd server && uv run python -m fullpod_server.deck_gen --check

# Needs a built engine (README step 1) and FULLPOD_OWNER_EMAIL (your
# account; the first sign-in link is printed in the log). ANTHROPIC_API_KEY
# turns LLM opponents on; without it every opponent is XMage's free AI.
server: web
	cd server && uv run uvicorn fullpod_server.app:app --host $(HOST) --port $(PORT) --ws-max-size 65536 --ws-max-queue 4

# Vite dev server with HMR (also reachable on the LAN), proxying API to :8484.
dev:
	cd web && npm run dev -- --host

# Container image (podman; docker works the same). Cold build ≈ 15–25 min
# (XMage maven build). Rebuilds are cheap because the Dockerfile is ordered by
# how often each input changes — a client-only change rebuilds the web stage
# and nothing else (docs/deploy-fly.md §5c). Card data comes in as an image,
# ghcr.io/narfman0/fullpod-oracle:latest (below); --pull=newer is what makes
# podman re-check the registry for a newer `latest`, as BuildKit does anyway.
# `make image-run` plays on http://localhost:8484 with LLM off and a persistent
# named volume for /data.
IMAGE ?= localhost/fullpod:dev
image:
	podman build --pull=newer -t $(IMAGE) .

# The card data image (Dockerfile.oracle): Scryfall's default_cards bulk and
# the code-independent seeds, a fresh snapshot every build (--no-cache). The
# oracle workflow publishes it weekly; `make oracle-push` does the same from
# here after a one-time `podman login ghcr.io`. `make oracle` alone builds it
# locally, which is also how a laptop `make image` gets one without pulling.
ORACLE_IMAGE ?= ghcr.io/narfman0/fullpod-oracle
oracle:           ## build the card data image locally (fresh Scryfall snapshot)
	podman build --no-cache -f Dockerfile.oracle --build-arg BUILT_FROM=$$(git rev-parse HEAD) \
	  -t $(ORACLE_IMAGE):latest -t $(ORACLE_IMAGE):$$(date -u +%Y-%m-%d) .

oracle-push: oracle  ## build and publish the card data image (podman login ghcr.io first)
	podman push $(ORACLE_IMAGE):latest
	podman push $(ORACLE_IMAGE):$$(date -u +%Y-%m-%d)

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
