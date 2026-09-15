# Full Pod dev shortcuts. See README.md "Setup (fresh clone)".
HOST ?= 0.0.0.0
PORT ?= 8484
export PATH := $(HOME)/.local/bin:$(PATH)

.PHONY: setup web server dev demo test engine image image-run

engine:           ## clone our mage-bench fork @ engine/mage-bench.pin, uv sync, mvn build
	engine/setup-engine.sh

setup:            ## deps for server + web (engine build is separate, see README)
	cd server && uv sync
	cd web && npm install

web:              ## build the React client into web/dist (served by the server)
	cd web && npm run build

test:
	cd server && uv run pytest -q

# Pre-generate AI gameplans for all precons (one Haiku call per deck, cached
# in ~/.fullpod/gameplans; a game generates its own on a cache miss anyway).
gameplans:
	cd server && uv run python -m fullpod_server.gameplan ../engine/mage-bench/data/decks/commander/*.json

# Real games: needs a built engine/mage-bench + ANTHROPIC_API_KEY (README step 1-3).
server: web
	cd server && uv run uvicorn fullpod_server.app:app --host $(HOST) --port $(PORT)

# No Java engine: instant scripted demo game, for UI work / testing from a phone.
demo: web
	cd server && FULLPOD_GAME_MODE=demo FULLPOD_START_ENGINE=0 \
		uv run uvicorn fullpod_server.app:app --host $(HOST) --port $(PORT)

# Vite dev server with HMR (also reachable on the LAN), proxying API to :8484.
dev:
	cd web && npm run dev -- --host

# Container image (podman; docker works the same). Cold build ≈ 15–25 min
# (XMage maven build + Scryfall bulk download); the maven cache mount makes
# rebuilds fast. `make image-run` plays on http://localhost:8484 with LLM off
# and a persistent named volume for /data.
IMAGE ?= localhost/fullpod:dev
image:
	podman build --build-arg MAGE_PIN=$$(cat engine/mage-bench.pin) -t $(IMAGE) .

image-run:
	podman run --rm -it -p 8484:8484 -v fullpod-data:/data --memory 8g --cpus 4 $(IMAGE)
