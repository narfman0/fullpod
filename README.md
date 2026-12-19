# Full Pod

[![CI](https://github.com/narfman0/fullpod/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/narfman0/fullpod/actions/workflows/ci.yml)
[![Deploy dev](https://github.com/narfman0/fullpod/actions/workflows/deploy-dev.yml/badge.svg?branch=deploy%2Fdev)](https://github.com/narfman0/fullpod/actions/workflows/deploy-dev.yml)
[![Engine pin](https://github.com/narfman0/fullpod/actions/workflows/engine-pin.yml/badge.svg)](https://github.com/narfman0/fullpod/actions/workflows/engine-pin.yml)
[![Oracle](https://github.com/narfman0/fullpod/actions/workflows/oracle.yml/badge.svg)](https://github.com/narfman0/fullpod/actions/workflows/oracle.yml)
[![Engine build (fork)](https://github.com/narfman0/mage/actions/workflows/seat.yml/badge.svg?branch=fullpod)](https://github.com/narfman0/mage/actions/workflows/seat.yml)

Import your 100-card singleton deck and play a rules-enforced game in the
browser against 1–3 opponents that actually pilot their decks — LLM pilots,
the engine's built-in AI, or other people at the same table.

**Plan:** https://claude.ai/code/artifact/80fb3065-6b99-4c96-8e01-95875e118beb
**Working notes:** `AGENTS.md` (decisions in force, conventions; open work is
one GitHub issue per task). **Design records:** `docs/README.md`.

## Layout

```
engine/mage/        XMage engine: our fork narfman0/mage @ engine/mage.pin (cloned, not
                    committed — see engine/README.md). One JVM hosts the games;
                    Mage.Player.Seat is our module in it (docs/rearch.md).
tools/              Project-local toolchain (Maven). Not committed.
server/             FastAPI orchestrator: accounts, event stream, engine driver,
                    LLM pilots, decks, usage ledger, health.
web/                React client: lobby, deckbuilder, ring-table board, replays.
docs/               What is built and why (present tense).
```

## Architecture (one paragraph)

XMage (MIT) is the sole authority on rules and legality. Our fork hosts games
in one JVM and renders XMage's per-decision questions — "choose among these
castable spells / targets / blocks" — as JSON over a loopback socket; the
browser and the LLM pilots answer from that list, so a model only ever picks
from engine-enumerated legal options. The orchestrator normalizes every engine
message into an append-only event stream, which powers the game log ("what
happened and why"), client-paced animations, undo, pause/resume and replays.
AI decks live in a registry where each deck carries a one-time generated,
cached gameplan.

## What it does

- **Decks**: Moxfield-style import with validation, a deckbuilder with card
  search, bracket estimate, mana curve and a per-card printing picker
  (Scryfall images at runtime; text-only mode keeps working).
- **New game**: your deck plus 1–3 opponents — bundled precons, AI-drafted
  decks by bracket 1–5 (generated once, then reused), or a random deck.
  "Quick game" plays the engine's own AI with no API key at all.
- **Opponents**: LLM pilots follow a per-deck gameplan and choose only among
  legal options; each AI seat is named after its commander. Pilot mistakes
  are visible in the log, not hidden.
- **The board**: opponents as seat tiles in a ring, your board below, hand
  docked at the bottom. Tap to cast, attack, block and target; hover, hold or
  right-click any card to read it; smart priority stops with a "Full
  control" toggle; undo to the start of a turn; keyboard shortcuts. Works on
  a phone.
- **Tables**: several humans in one pod via join codes; per-seat streams;
  a disconnect grace period.
- **Save, resume, replay**: a game is its seed plus the recorded decisions,
  so it can be paused, resumed, and replayed; game histories can be shared.
- **Accounts and ops**: sign-in by magic link or password, personal access
  tokens, open sign-up by confirmed email, per-user and global daily budgets, a usage ledger,
  owner health/metrics pages, problem reports from the client, a headless
  client for smoke games.

## Setup (fresh clone)

This repo is Full Pod's own code. The engine (`engine/mage`, our XMage fork)
is a large clone and is **not committed** — set it up alongside:

```bash
# 0. System deps (Fedora): a JDK
sudo dnf install java-25-openjdk-devel
pip install --user uv
# 1. Engine: clones narfman0/mage at engine/mage.pin, downloads Maven into
#    tools/maven, builds the seat host (slow the first time: Mage.Sets) and the
#    card DB. Idempotent.
make engine            # = engine/setup-engine.sh
# 2. Card data: downloads Scryfall's default_cards bulk (~90 MB, once) and
#    builds the derived artifacts from it — none of them are committed:
make data              # = python -m fullpod_server.preprocess
# 3. Your account: sign-in is always required, and this address is the owner.
#    The first sign-in link is printed in the server log (no mail setup needed);
#    afterwards flip "Open sign-in" on the Admin page so testers can just type
#    an email.
export FULLPOD_OWNER_EMAIL=you@example.com
# 4. API key for LLM pilots (optional — without it every opponent is XMage's
#    free built-in AI). Export ANTHROPIC_API_KEY, or on a dev box:
echo 'ANTHROPIC_API_KEY=sk-ant-...' > .env
# 5. Server + web client (see Makefile below):
make setup && make server   # then open http://localhost:8484
```

Every environment variable is in `docs/configuration.md`.

### Dev shortcuts (Makefile)

Every target binds `0.0.0.0:8484` so a phone on the same LAN can hit
`http://<this-machine's-ip>:8484` (override with `HOST=`/`PORT=`).

```bash
make engine   # clone+build the engine (step 1 above); safe to re-run
make setup    # uv sync + npm install
make server   # build web + run with the XMage engine (steps 1–4 done)
make dev      # Vite dev server with HMR on the LAN, proxying /api + /ws to :8484
make data     # derived data: engine card list, flavor-name aliases, card index
make smoke    # a CPU game against a live engine, end to end (docs/api.md)
make test     # server pytest; no engine checkout needed
make lint     # ruff check + ruff format --check
make web-check  # build the client (tsc -b) and run its tests (docs/web-tests.md)
make check    # all three — this is exactly what CI runs
make deploy   # the dev box on Fly (docs/deploy-fly.md); prod is deliberate
```

CI (`.github/workflows/ci.yml`) runs the server checks, builds the client
with `tsc -b` and runs its vitest suite. It never builds the engine: the tests get their precons from
`server/tests/data/mage-root`, so the whole suite runs on a machine that has
never cloned `engine/mage`. Pushing a vetted SHA to `deploy/dev` promotes it
to the dev box; `main` never auto-deploys.

## Legal posture (short version)

Gameplay and card data stay free; no publisher marks, trade dress, or bundled
card images (Scryfall-hotlinked at runtime only); Fan Content disclaimer
everywhere; play feature kept separable from deck tools. Full checklist in the
plan, §07.

## License

The code in this repository is MIT-licensed; see `LICENSE`.
