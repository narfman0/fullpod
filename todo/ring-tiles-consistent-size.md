# Ring tiles: every opponent's board tile is the same size

The seat tiles in the ring (`.ring .seat`, `Seat` in `Board.tsx`) size
themselves to their content: the miniature battlefield wraps as many
lines as its permanents need (capped at 12 thumbs plus "+N", fewer on
a phone), so one opponent with three lands is a short tile, the one
with a full board is three times as tall, and the ring's grid rows
(`align-items: start`) leave ragged gaps under the short ones. It looks
like three unrelated cards on the felt, not three seats at one table,
and the tile you are looking for moves as boards grow. Owner
(2026-09-17): "make opponents board state consistent size."

Make the tiles one size: the same height across the ring (the ring is a
grid — `align-items: stretch` gets the row's tiles equal; the
`ring-3` layout's raised far seat keeps its offset), and a mini
battlefield that fits that height rather than dictating it — a fixed
number of lines at the mini thumb size (two lines is a good default:
creatures on the first, the rest on the second, in row order as today),
with the "+N" marker for what doesn't fit, so a tile never grows because
someone played more lands. The thumb cap (`miniLimit`) then comes from
the lines and the tile's width, not a constant. Consider whether the
tile's height should also hold still across turns (a minimum height
even when a board is empty), so seats don't jump when the first
permanent lands.

While `miniLimit` is being rewritten: a zone move whose destination
thumb is cut by the "+N" lands on the tile today (`docs/board-ui.md`
"Known gaps"); with the cap now a function of the tile, decide the motion
target for a hidden card — the "+N" marker is the obvious one — and
close that line of the gap.

Check at 390 (three across, the compact container query in `board.css`
"Compact ring tiles"), 844×390 (edge columns) and 1440 px with 1, 2 and
3 opponents and card size 1–3 (the minis scale with `--card-scale`, so
"two lines" at scale 3 is a tall tile; that is fine as long as every
tile is that tall). Decisions still glow and tap by card id, and a card
the pending decision refers to stays visible past the cap. The focus
view is unchanged. `docs/board-ui.md` "Table layout" records the
decision.
