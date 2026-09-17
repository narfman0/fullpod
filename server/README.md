# Full Pod server

FastAPI game server: rules-enforced games with a human seat (you) and LLM
opponents, everything flowing through an append-only event stream.

## Run

```bash
cd server
uv sync
# Demo mode (no engine, instant — for UI work):
uv run uvicorn fullpod_server.app:app --port 8484
# Real games need the built engine (`make engine` at the repo root) and
# FULLPOD_OWNER_EMAIL; ANTHROPIC_API_KEY turns LLM opponents on (`docs/configuration.md`).
```

Build the web client (`cd web && npm install && npm run build`) so the server
can serve it, or run `npm run dev` for the Vite dev server with API proxy.
Open http://localhost:8484 and click "Start game vs AI".

## Modules

- `events.py` — append-only event stream (JSONL persist + live fanout). The spine.
- `decisions.py` — DecisionRouter: drivers `ask()` a seat, browser answers.
- `bridge_protocol.py` — pure ActionResult ⇄ decision translation (unit tested).
- `game.py` — Game/GameRegistry + ScriptedDemoGame (fast E2E fake).
- `xmage_game.py` — real driver: spawns XMage server + observer + AI pilot +
  human bridge; routes the human seat's decisions to the browser; tails engine
  events into the stream.
- `app.py` — HTTP + websocket + static web client.

## Status (2026-09-14)

Phase-1 vertical slice WORKS end to end: a real 1v1 Commander game (random
precons) starts, deals hands, the human seat mulligans and plays from the
browser via the websocket protocol, the engine enumerates legal options
(verified: turn-1 land choices), the AI opponent plays alongside, and events
stream live with reconnect catch-up.

### Startup speed
The XMage server runs as ONE shared daemon (`xmage_launch.XMageServer`),
started at app boot (lifespan) and reused by every game — its ~12s boot +
card-DB load is paid once, not per game. All JVMs launch via direct `java -cp`
with a disk-cached classpath (`compute_classpath`, `~/.fullpod/classpath/`),
not `mvn exec:java`. Result: **~22s to first decision** (was ~36s), the
remainder being the per-game observer + two bridge JVMs each loading the card
DB. Set `FULLPOD_START_ENGINE=0` to skip the engine (demo mode / tests).

Next speed lever (#3, optional): a warm pool of keepAlive observer + bridge
JVMs (card DB pre-loaded), joining each game via stdin command / `join_table`.
Would cut the remaining ~22s to single digits. Not done — measure whether 22s
is good enough first.

### Known follow-ups
- `board.state` events carry raw bridge board JSON; the web client renders the
  log + decisions but not yet a visual board (Phase-2 animation work).
- Rollback/undo: needs the bridge patch from the integration notes (no rollback
  MCP tool yet; approval dialog is ignored by the bridge).
- The path dep on the gitignored engine checkout is temporary; the bridge fork gets
  absorbed into this repo later.
