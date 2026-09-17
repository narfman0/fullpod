# Deck pickers: one "Decks" list — yours on top, precons below — instead of "Your decks" plus a picker

`NewGame.tsx` step 2 says "Your decks", lists them, then an "Or" divider, "A
precon" (opens `PreconPicker`) and "Random precon". The pod table
(`PodTable.tsx`) has "Your deck": Random precon, your decks as buttons, and a
precon typed by name into a datalist. Two shapes for one choice, and the
precons — most people's first game — are a step away in both.

Wanted: one section headed **Decks**. Your decks first (as now), then the
precons below in the same list, filterable (the lobby's Decks tab already
has a precon filter — same control). "Random precon" stays as one entry.
The same shape on the pod table, so a seat picks its deck the way a solo
game does. Empty state: no "no decks yet" apology up top — the precons are
right there.

Keep `SeatChoice` and the `GameCreate` seat shape as they are; this is
presentation. Check it at phone width (the lobby is used from phones on the
LAN, `README.md`); `docs/board-ui.md` if anything about the lobby is
recorded there.
