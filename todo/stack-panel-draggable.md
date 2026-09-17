# The stack panel is draggable — put it wherever you want on the table

The stack (`StackView`, `.stack-panel` in `board.css`) is a sticky panel
pinned to the top-right of the table (`position: sticky; top: 4px;
align-self: flex-end; width: min(250px, 60%)`), which is the one spot
it can be. It covers whatever sits under the top-right of the table — a
ring tile, or the right end of your creature row on a phone — and a
long stack grows down over more of it. Owner (2026-09-17): "make the
stack window draggable, so we can move it wherever we want."

Drag by the title bar (`.stack-title`), with pointer events so mouse
and touch both work (`setPointerCapture`; a drag must not start the
item's tap-to-inspect, and a tap on the title with no movement is still
nothing). While it has been moved it is `position: fixed` at the
dragged offset, clamped to the viewport (never off-screen, never under
the hand dock or the action bar), and stays put across board updates
and stack changes — the panel re-renders on every event, so the
position lives outside the component (a ref or `settings.ts`, see
below), not in `useState` that a remount would lose. Untouched, it sits
where it is today, so nobody has to learn anything.

Remember the spot per browser like any other preference — `settings.ts`
is the one place (`docs/board-ui.md` "Settings"), a `stackPos` that is
null until moved; a "reset" is dragging it back or a small ↺ on the
title, not a settings row. On a phone the panel is `60%` wide and the
viewport changes with the keyboard and orientation: clamp on every
render, not only on drop, and drop the saved position when it would be
off-screen. The replay (`Replay.tsx`) shows no stack panel today; if it
grows one it shares the CSS. `docs/board-ui.md` "The stack" gets the
paragraph.
