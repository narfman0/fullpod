# The board lists seats in turn order: the ring and "Pass until X's end step" follow the engine's player list, not the alphabet

Found by the engine-vs-product pass (2026-09-18). `Views.stablePlayers`
puts the seat itself first and sorts the rest by engine username
(`P2-…`, `AI1-…`, `CPU1-…`). The client keeps that order: the ring of
opponent tiles is `board.filter(!is_you)` (`Board.tsx`), and the
"Pass until *X*'s end step" menu names `board[you - 1]`
(`DecisionPanel.PassUntilMenu`). The server's hold, meanwhile, is keyed
to the real previous seat (`XMageGame.prev_seat_user`: humans then AIs,
the `create_game` order, which is the engine's turn order). The two agree
only by accident at a one-human table, because `AI1 < AI2 < AI3`. At a
mixed table — you, a second person, two AIs — turn order is P1, P2,
AI1, AI2, the board reads You, AI1, AI2, P2, the menu offers "Pass until
P2's end step" and the server holds for AI2's. A CPU beside an AI seat
(`AI2 < CPU1`) is out of order even alone. The engine has the truth in
`game.getState().getPlayerList()` (add order, the turn cycle whoever
starts).

## What to build

- `Views.players` orders by the game's player list, rotated so the seat
  itself is first; no sort by name. `stablePlayers` keeps a
  deterministic tie-break for a view without a game (none today).
- Each player entry carries `turn_order: n` (0 = the seat itself) so a
  client or a replay can lay the ring out without trusting array order.
- The client's ring and `PassUntilMenu` use that order; the "previous
  seat" is `turn_order == players - 1`. `prev_seat_user` stays as the
  server's own check and a test asserts the two agree for a mixed table.
- Goldens compare `board` as a list: regenerate after the order change
  (`make regen-golden`, sequential, then the stability re-run —
  memory note on fork goldens), and say so in the commit.
- Record in `docs/board-ui.md` "Table layout" (ring order is turn order,
  clockwise from you) and `docs/engine-ui-surface.md` (`players` row).
