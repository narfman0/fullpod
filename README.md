# Full Pod

Import your 100-card singleton deck and play a rules-enforced game in the
browser against 1–3 AI opponents that actually pilot their decks.

**Working domain:** fullpod.gg (tentative)
**Plan:** https://claude.ai/code/artifact/80fb3065-6b99-4c96-8e01-95875e118beb

## Layout

```
engine/mage-bench/   XMage engine + bridge/observer/pilot from our mage-bench fork (cloned, not committed —
                    see engine/README.md). Validates cost / latency / invalid-action
                    rate before any product code.
tools/              Project-local toolchain (Maven). Not committed.
server/             (Phase 1) Orchestrator: sessions, event store, LLM routing.
web/                (Phase 1) React client: board, log, animations.
docs/               Decisions and notes.
```

## Architecture (one paragraph)

An unmodified, headless XMage server (MIT) is the sole authority on rules and
legality. A Java bridge (forked from mage-bench) translates XMage's per-decision
callbacks — "choose among these castable spells / targets / blocks" — into LLM
tool calls, so the model only ever picks from engine-enumerated legal options.
An orchestrator normalizes all engine messages into an append-only event stream,
which powers the game log ("what happened and why"), client-paced animations,
and undo. AI decks come from a registry where each deck carries a one-time
generated, cached gameplan. Precons seed the registry.

## Setup (fresh clone)

This repo is Full Pod's own code. The XMage + LLM-pilot engine harness
(`engine/mage-bench`) is a large third-party clone and is **not committed** — set
it up alongside:

```bash
# 0. System deps (Fedora): JDK + Xvfb (the headless observer needs a display)
sudo dnf install java-25-openjdk-devel xorg-x11-server-Xvfb
pip install --user uv
# 1. Engine harness: clones GregorStocks/mage-bench at a pinned commit, applies
#    engine/patches/mage-bench.patch, syncs its venv, downloads Maven into
#    tools/maven and builds Java (~6 min first time). Idempotent.
make engine            # = engine/setup-engine.sh
# 2. Card data: point FULLPOD_ORACLE_JSONL at your copy of Scryfall's oracle
#    bulk (the dev box keeps one under ~/workspace/), then build the derived
#    artifacts — none of them are committed:
make data              # = python -m fullpod_server.preprocess
# 3. Your account: sign-in is always required, and this address is the owner.
#    The first sign-in link is printed in the server log (no mail setup needed);
#    afterwards flip "Open sign-in" on the Admin page so testers can just type
#    an email.
export FULLPOD_OWNER_EMAIL=you@example.com
# 4. API key for LLM pilots (optional — without it every opponent is XMage's
#    free built-in AI). Export ANTHROPIC_API_KEY, or on a dev box:
echo 'ANTHROPIC_API_KEY=sk-ant-...' > engine/mage-bench/.env
# 5. Server + web client (see Makefile below):
make setup && make server   # then open http://localhost:8484
```

### Dev shortcuts (Makefile)

Step 5 is wrapped in the root `Makefile`; every
target binds `0.0.0.0:8484` so a phone on the same LAN can hit
`http://<this-machine's-ip>:8484` (override with `HOST=`/`PORT=`).

```bash
make engine   # clone+patch+build the XMage harness (step 1 above); safe to re-run
make setup    # uv sync + npm install (needs engine/mage-bench cloned for the path dep)
make server   # build web + run with the XMage engine (steps 1–4 done)
make dev      # Vite dev server with HMR on the LAN, proxying /api + /ws to :8484
make data     # derived data: engine card list, flavor-name aliases, card index
make test     # server pytest (164 tests, ~7s; no engine checkout needed)
make lint     # ruff check + ruff format --check
make check    # both — this is exactly what CI runs
```

CI (`.github/workflows/ci.yml`) runs the server checks on Python 3.12 (what the
image ships) and builds the client with `tsc -b`. It never builds the engine:
`mage-scripts` is skipped at install time and the tests get their precons from
`server/tests/data/mage-root`, so the whole suite runs on a machine that has
never cloned `engine/mage-bench`.

AI opponents: the lobby can play a random precon, a generated deck at
bracket 1–5 (generated on first use, then reused), or a specific generated
deck; generated decks and their gameplans are persisted under `~/.fullpod/`.

The UI is responsive: under ~760px the deckbuilder becomes Search/Deck tabs and the
game log becomes a collapsible drawer under the board.

## Status (2026-09-15) — playable, on your phone

Full loop WORKS: build/import a deck (Moxfield-style, choose printings) → **New game**
wizard (your deck · 1–3 AI opponents: precons, generated decks by bracket 1–5,
or random) → play on a ring-table board vs Haiku pilots that follow a per-deck
gameplan, **~6–7s to first decision** with the warm engine pool. Details:

- **Board**: opponents as seat tiles in a ring, your board below, hand docked at
  the bottom; tap glowing cards to cast/play, tap creatures + "Attack with N",
  tap blocker then attacker, tap targets; hold any card to read it. Smart
  priority stops (toggle "Full control" for every window).
- **Opponents**: LLM pilots (Haiku + gameplan) or XMage's built-in AI (free,
  unlimited — "Free practice"); 97 bundled precons; generated decks by bracket 1–5
  (Opus drafts, validated, persisted in `~/.fullpod/ai-decks`); every AI deck
  gets a cached Sonnet gameplan; the AI seat is named after its commander.
- **Deckbuilder**: search, bracket estimate (Game Changers), mana curve,
  per-card printing picker (Scryfall, cached).
- **Ops**: `Table ready in Ns` per game; `GET /api/usage` cost ledger with a
  daily budget (`FULLPOD_DAILY_BUDGET_USD`); `Leave game` aborts and kills the
  per-game processes; server restarts abort games honestly.
- `docs/save-resume.md` — investigation + recommendation for resuming games.
- `TODO.md` — what's next (friends & multiplayer, save/resume, undo, …).

`server/`: FastAPI + event stream + card/deck/precon/AI-deck services + XMage
driver (N-seat) + warm pool. `web/`: React (lobby, wizard, deckbuilder, ring
board). ~100 server tests.

## Phase 0 status

- [x] Toolchain: Java 25, Maven 3.9 (local, `tools/`), Python + uv, Node 22, ffmpeg
- [x] mage-bench cloned and Python deps synced
- [x] Java build (~4 min)
- [x] Free CPU-vs-CPU game runs (no API keys) — full game to GAME_OVER in ~1 min.
      Known wart: the Swing spectator window doesn't exit after game over and
      blocks the orchestrator's finalize until closed (kill it or close it).
- [x] Claude-piloted game ran: 4× Haiku, 51 turns, 43 min, ~0.2% invalid
      actions, $25.75 uncached → see docs/phase0-metrics.md. Verdict: works;
      cost levers (caching, auto-pass, trimming) are Phase-1 requirements.
- [x] Java version discrepancy fixed: installed `java-25-openjdk-devel`
      system-wide (Fedora 44 no longer packages JDK 21). Full rebuild of the
      bridge module chain verified clean on JDK 25 (project compiles with
      `--release 21`, so a newer JDK is fine). `tools/jdk` (Temurin 21) kept
      as a pinned fallback if a JDK-25 incompatibility ever surfaces.

## Legal posture (short version)

Gameplay and card data stay free; no publisher marks, trade dress, or bundled
card images (Scryfall-hotlinked at runtime only); Fan Content disclaimer everywhere;
play feature kept separable from deck tools. Full checklist in the plan, §07.
