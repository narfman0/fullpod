# Five Forests in hand are one pile with a count, the way the battlefield already stacks them

The battlefield folds cards that render pixel-identically into a counted
pile (`bucketPiles` / `PileView` in `web/src/Board.tsx`,
`docs/board-ui.md` "Battlefield stacking"). The hand does not: it renders
every card as itself. It is the one treatment that shrinks the *count*
rather than the card, so a land-heavy hand of twelve becomes six or seven
things to look at, and it composes with the fan (`docs/board-ui.md`
"A big hand fans") — fewer items means less overlap.

Split out of `big-hand-fits-the-dock` (2026-09-19) because it does not
drop in cleanly, and the reason is the thing to design, not to code
around.

## Why it isn't a one-liner

`HandDock` doesn't use `CardRow`, so it isn't a matter of passing
`group`. The fan is the obstacle:

- **Three tap meanings would collide.** A pile's rule is "exactly one tap
  meaning at a time": marked → tap acts, unmarked → tap expands in place.
  The overlapped fan's rule is "tap lifts, tap the lifted card acts".
  Composed naively a tap on a covered, unmarked pile could mean lift *or*
  expand, which is exactly the ambiguity both rules exist to prevent.
  Decide it the same way the fan does — per hand state, not per card —
  and write down what "expand in place" means inside a fan that is
  already at its 24 px floor.
- **The fan counts items, not cards.** `--n` / `--gaps` are the rendered
  item count, so they follow naturally; but an expanded pile changes that
  count mid-gesture, and the lift is an index into the row.
- **Motion anchors.** `captureRects` keys on `data-id`; a pile renders
  one id for many cards, so a card leaving a pile for the stack needs the
  battlefield's answer here too.

## Do

Fold identical cards in hand into `PileView`, with one tap meaning at a
time in every hand state (fitting and overlapped), the lift working over
items, and a note in `docs/board-ui.md` under "A big hand fans" saying
what a tap means where. Check at 1280 with a hand of twelve where seven
are Forests, and at 568 × 320.
