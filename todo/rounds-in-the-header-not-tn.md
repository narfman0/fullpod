# The turn counter: drop the "Tn" from the action bar and show the round up top

The action bar's context line (`prettyContext` in `game/DecisionPanel.tsx`)
reads "T7 · Precombat main · your turn": the engine's turn number, which
counts every player's turn, so T7 at a four-player table is the second
time round and means nothing to a Commander player. Owner (2026-09-17):
"instead of Tn where n is the number of turns, remove that label entirely,
and put rounds up top."

Wanted:

- The `Tn` goes from the context line everywhere it is shown (the action
  bar, the button panel, the waiting bar if it carries one). "Precombat
  main · your turn" is the line. `report.tsx` `prettyWhere` ("turn 3,
  precombat main" in a report note) can keep the engine's turn number — a
  report is for the host and the number is what the record says — or say
  the round; either way it stays in sync with the log line.
- **Round N** in the game header, next to the title, counted from the event
  stream, not from board state: every turn opens with an `engine.message`
  "— Turn N (Player) —" (`engine_record.py` `turn_change`; `Replay.tsx`
  already parses it for its stops). Round 1 starts at the first of those;
  a new round starts when a turn begins for a player who has already had
  one in the current round — so a table that loses a player keeps counting
  correctly, and a two-player game's rounds are what a duel calls turns.
  Put the counting in one helper (`game/` beside `prettyContext`) so the
  replay's position readout (`T{turn} · i/n`) can say the round too.
- The "turn" pill on the active seat (`.turn-badge`) is unrelated and
  stays.

Check the 390 px header (it scrolls horizontally; the round should be
visible without scrolling — it can go right after the title). `docs/board-ui.md`
"Decisions the board couldn't answer" / wherever the context line is
recorded gets the change.
