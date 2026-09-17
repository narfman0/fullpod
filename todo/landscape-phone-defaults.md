# Landscape phones: a default card scale that fits, and a look at the shapes nobody has checked

The short-screen layout exists (`board.css` "Landscape phones / short
screens": at `(max-height: 520px) and (min-width: 640px)` the ring
becomes left and right edge columns so my board keeps its height, hand
cards drop to 56 × 78, and the compact-tile container query makes the
edge tiles usable) and was verified once at 844 × 390 with three
opponents (`docs/board-ui.md` "Table layout"). But the defaults don't
know it is there:

- **Card scale defaults to 2 on a landscape phone.** `settings.ts`
  `defaults()` picks 2 whenever `(min-width: 761px)` matches, which an
  844-wide phone does, and the phone card faces at `board.css`
  `@media (max-width: 760px)` don't apply either — so a fresh player in
  landscape gets desktop faces at 2× (208 × 290 px cards on a 390 px tall
  screen) in the middle column; my board overflows behind its zone strip
  and the hand dock takes most of what is left. That is the "Known gaps"
  entry, and it is the difference between "supported" and "works after
  you find the slider". The default should consider height as well as
  width — `(min-width: 761px) and (min-height: 521px)` → 2, else 1 — and
  the face breakpoint at line ~291 probably wants the same shape, so a
  short screen gets the phone faces at scale 1 whatever its width. A
  saved `cardScale` is the player's choice and stays; only the default
  moves.
- **Only one shape has been looked at.** 640–760 wide × ≤ 520 tall
  (smaller phones) gets the edge ring with the phone faces; under 640
  wide, landscape gets the portrait layout in a ~360 px tall viewport,
  which nobody has seen. Look at 844 × 390, 740 × 360 and 640 × 360
  (1, 2, 3 opponents) in the headless-Firefox harness and decide whether
  the 640 px floor on the edge-ring query is right or should be lower.
- **Vertical padding is portrait's.** Header, `.action-bar`, `.hand-dock`
  and `.table` keep their portrait padding in the short-screen query;
  a few pixels each add up at 390 tall. Consider whether the hand dock
  should be a single shorter row there.

The stack panel (`todo/stack-panel-draggable.md`) sits `sticky; top: 4px`
over the right edge column — exactly a ring tile — in this layout, and the
ring tiles task (`todo/ring-tiles-consistent-size.md`) already checks
844 × 390, so this belongs in the same batch. `docs/board-ui.md` "Known
gaps" loses its landscape line and "Settings" records the default rule.
