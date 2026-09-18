# Peek an opponent's board: hover, hold an arrow key, hold the seat head

Report `94e936c39e` (game `d4f5082bbb84`, `tester.a`, idea): "hot keys to
temporarily expand an opponent's board. e.g. SHIFT-[1-9] will bring up
that player's board but it auto-hides when released." Today a tap on a
ring tile focuses that seat (`docs/board-ui.md`: full-size board, "←
Table" back) — the sticky version of what was asked; there is no
momentary one. Shift+digit is a two-hand chord, reports `key: "!"` (so
`shortcuts.tsx` would need `e.code`), and 1–9 is over-spec'd for a ring
of at most three opponents.

Do the momentary peek three ways, all the existing focus view:

- **Arrow keys, spatial.** `←` `↑` `→` = the seat in that ring position
  (`↑` the far seat of three; with one opponent any of them), `↓` = your
  own board. Hold = peek, released = back to the table; a tap (< ~250 ms)
  focuses like tapping the tile, and the same arrow again, or Esc with
  nothing else to cancel, is "← Table". Not `repeat`; a window blur while
  held ends the peek.
- **Hover (mouse).** The pointer resting on a ring tile's *head* (name /
  life strip — the minis have their own card peek) opens the seat's board
  the way `CardPeek` opens a card; leaving the focus view closes it. Not
  while the seat is targetable (the swap would move the tap target).
- **Touch.** A hold (`useLongPress`, ~450 ms) on the seat head peeks;
  lifting the finger returns. A tap still focuses.

Add the arrows to the cheat sheet, record it in `docs/board-ui.md`
"Keyboard" and the ring section, and move the report along.
