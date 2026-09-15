# Full Pod

Import your real Commander deck and play a rules-enforced game in the browser
against 1–3 AI opponents that actually pilot their decks.

**Working domain:** fullpod.gg (tentative)
**Plan:** https://claude.ai/code/artifact/80fb3065-6b99-4c96-8e01-95875e118beb

## Layout

```
spike/mage-bench/   Phase-0 spike: XMage + LLM-pilot harness (cloned, not committed —
                    see spike/README.md). Validates cost / latency / invalid-action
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
(`spike/mage-bench`) is a large third-party clone and is **not committed** — set
it up alongside:

```bash
# 0. System deps (Fedora): JDK + Xvfb (the headless observer needs a display)
sudo dnf install java-25-openjdk-devel xorg-x11-server-Xvfb
pip install --user uv
# 1. Engine harness: clones GregorStocks/mage-bench at a pinned commit, applies
#    spike/patches/mage-bench.patch, syncs its venv, downloads Maven into
#    tools/maven and builds Java (~6 min first time). Idempotent.
make engine            # = spike/setup-engine.sh
# 2. Card data: the server reads ~/workspace/mtg/oracle-cards.jsonl (Scryfall
#    oracle bulk). Point FULLPOD_ORACLE_JSONL at your own copy if elsewhere.
# 3. API key for AI pilots:
echo 'ANTHROPIC_API_KEY=sk-ant-...' > spike/mage-bench/.env
# 4. Server + web client (see Makefile below):
make setup && make server   # then open http://localhost:8484
```

### Dev shortcuts (Makefile)

Steps 4–5 (and a no-engine mode) are wrapped in the root `Makefile`; every
target binds `0.0.0.0:8484` so a phone on the same LAN can hit
`http://<this-machine's-ip>:8484` (override with `HOST=`/`PORT=`).

```bash
make engine   # clone+patch+build the XMage harness (step 1 above); safe to re-run
make setup    # uv sync + npm install (needs spike/mage-bench cloned for the path dep)
make demo     # build web + run the server WITHOUT the Java engine: instant scripted
              #   demo game (FULLPOD_GAME_MODE=demo FULLPOD_START_ENGINE=0) — good
              #   for UI work and phone testing
make server   # build web + run with the real XMage engine (steps 1–3 done)
make dev      # Vite dev server with HMR on the LAN, proxying /api + /ws to :8484
make test     # server pytest
```

AI opponents: the lobby can play a random precon, a generated deck at
bracket 1–5 (generated on first use, then reused), or a specific generated
deck; generated decks and their gameplans are persisted under `~/.fullpod/`.

The client never picks the game mode — the server does (`FULLPOD_GAME_MODE`,
default `xmage`), so the same build works on a box without the engine. The UI
is responsive: under ~760px the deckbuilder becomes Search/Deck tabs and the
game log becomes a collapsible drawer under the board.

## Phase 1 status (2026-09-14) — playable

Full loop WORKS: build/import a deck (Moxfield-style) → save → start a game with
YOUR deck → play on a visual board vs a Haiku AI pilot, ~22s startup. `server/`
(FastAPI + event stream + card/deck services + XMage driver), `web/` (React:
lobby, deckbuilder, board). 40 server tests green. See `docs/phase1-shipped.md`.
Next: animations, undo, fuller deck validation.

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

Gameplay and card data stay free; no WotC marks, trade dress, or bundled card
images (Scryfall-hotlinked at runtime only); Fan Content disclaimer everywhere;
play feature kept separable from deck tools. Full checklist in the plan, §07.
