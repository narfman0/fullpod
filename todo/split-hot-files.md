# Split the files every change touches

Refactors that reduce the conflict surface between parallel tasks
(`docs/multi-agent.md`). Splitting `todo/` into one file per task
removed the worst offender; the source files are still hot. Measured
2026-09-17 over the 195 commits since 2026-09-14 (files touched, of 195):

| file | touches | lines | now |
|---|---|---|---|
| `server/.../app.py` | 54 | — | already split 2026-09-16 (`docs/server-layout.md`); most touches predate it |
| `web/src/app.css` | 52 | 780 | one file for every style |
| `web/src/types.ts` | 45 | 487 | one file for every protocol shape |
| `server/.../xmage_game.py` | 35 | 765 | carved into named steps, still one class |
| `web/src/GameView.tsx` | 34 | 906 | one 780-line component plus three small ones |
| `web/src/api.ts` | 32 | — | four helpers; every route adds a line |

Do the split where two tasks are actually running at once, which today
means the UI task, the pods task and the game-privacy task all landing
in the same sprint:

- **`app.css` by feature.** It is append-only in arrival order — `Lobby`,
  `Game`, then `Lobby: opponent picker`, `Lobby: precons`, `New game
  wizard`, `Tables (pods)`, `History + replay` … The section comments
  already name the files: `lobby.css` (lobby, wizard, precons, tables,
  recent games, login), `board.css` (game, table ring, zones, command
  zone, stack, motion), `report.css`, `deckbuilder.css`, `health.css`,
  with `app.css` keeping the base rules and the mobile breakpoints.
  Vite takes several `import './x.css'` lines; no tooling change. Lowest
  risk, highest payoff: the pods and UI tasks both add styles.
- **`types.ts` by domain**, or generate it. `code-health.md` already
  wants `types.ts` generated from the OpenAPI schema once the last two
  `payload: dict` routes have models; that ends the hand-edits entirely.
  Until then, split it along its own comments: `types/protocol.ts` (WS +
  decisions), `types/board.ts` (the board shape), `types/lobby.ts`
  (tables, decks, history), `types/health.ts`. Re-export from `types.ts`
  so imports don't move.
- **`GameView.tsx`**: the three decision widgets (`OptionButton`,
  `MultiAmount`, `Amount`) and the decision prompt they serve are one
  `DecisionPanel.tsx`; the websocket / replay-stream plumbing is one
  hook (`useGameStream`). The remaining component is the layout. The UI
  task owns this file today, so do it there or after it lands.
- **`xmage_game.py`**: the human loop (`_human_loops`, `_human_loop`,
  `_next`, `_answer`, `_relay_chat`, ~120 lines) and the engine event
  relay (`_tail_engine_events`, `_drain_engine_events`,
  `_forward_engine_event`, ~100 lines) are the two halves every engine
  and every UI change touch respectively; each is a module with the
  game as its argument. Only worth it if an engine task and a runtime
  task overlap.
- **`api.ts`** stays: a new route is one line, and a rebase resolves it.

Not a solo-dev concern: a rebase resolves the usual one-line collision.
Take one bullet when the collision it names has happened.
