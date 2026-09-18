# A big hand fits the dock: cards overlap to fit the width and the one under the pointer lifts clear

Today `HandDock` (`web/src/Board.tsx`) is a flat `.hand-row`: fixed-width
cards, an 8 px gap, `overflow-x: auto` (`docs/board-ui.md` "Table layout").
Seven cards fit; a card-draw deck at twelve or more spills off the right
and the only way to see the rest is the thin scrollbar or a drag — and
the cards out of view are exactly the ones you forgot you had. On a
landscape phone the row overflows at five.

## Treatments considered

- **Overlap to fit (the fan), hovered card lifts clear.** The row's
  width and `--cw` are both known, so `gap` becomes
  `max(−(cw − 24px), (width − n·cw) / (n − 1))` — full spacing while it
  fits, then each card slides under the next, never past a 24 px sliver
  (enough to read the mana cost and the first word of the name on the
  overlapped edge). Hover / focus / `selected` raises that card
  (`translate: 0 −4px` already does this) and gives it `z-index` so it
  is read whole; the neighbours don't move. Every card is always on
  screen; nothing scrolls. This is what every paper player does with a
  big hand and what the digital clients do, so it needs no learning.
- **Shrink to fit.** Lower `--card-scale` for the hand until n cards
  fit. Simple, but the hand becomes unreadable before it fits — twelve
  cards on a phone are 30 px wide — and it fights the owner's explicit
  per-area scale slider (`--hand-scale`), which would then lie.
- **Wrap to a second row.** Keeps every card whole but steals table
  height, and the short-screen rule (390 px) has none to give; the hand
  would push my battlefield off.
- **Fold identical cards into piles.** The battlefield already does this
  (`PileView`, "Exactly one tap meaning at a time"): five Forests in hand
  as one pile with a count, tapping acts on the first. Worth doing on
  its own — it's the one treatment that shrinks the *count*, not the
  card — but it doesn't solve a hand of twelve different spells.
- **Open the hand as a sheet.** Tap the "Your hand · 12" label to open
  `ZoneViewer` at full size, like graveyard and exile. Good as an escape
  hatch, poor as the primary view: it covers the board you're deciding
  against.

## Do

1. The fan, as the default treatment of `.hand-row`. Measure the row
   (`ResizeObserver`, or `container-type: inline-size` with the gap as
   a CSS calc on `--n` and `--cw` — prefer the CSS-only form if the
   calc works, so there is no JS layout pass). Overlap starts only when
   needed; a seven-card hand looks exactly as it does today. The lifted
   card is the hovered, focused (keyboard) or `selected` one.
   `.hand-row .bcard.selected` keeps its raise. The glow/actionable
   rings must survive being overlapped — check the ring on the covered
   side isn't clipped by the neighbour.

   **On touch** there is no hover, and a phone never peeks ("One
   control per button"), so the lift is a gesture of its own, and the
   tap meaning is decided per *hand state*, never per card, so it's
   never ambiguous which it is:
   - Hand fits (no overlap): exactly today — tap acts, hold reads.
   - Hand overlapped: a **scrub** lifts. Touch the fan and slide
     sideways; whichever card is under the finger raises (the others
     stay put), and on release it stays raised. The whole strip is the
     target, not the 26 px sliver, and the row no longer scrolls
     horizontally, so the drag is free — `useLongPress` already cancels
     tap and hold past 10 px of movement, so a scrub fires neither. A
     tap on a covered card lifts it too (same as a zero-length scrub).
     A tap on the *lifted* card acts; hold on it reads; a tap anywhere
     else in the dock drops it. A covered card can't be cast blind.
   - Floor: with the 24 px sliver, 568 wide holds ~22 cards before the
     fan gives up and the row scrolls again (the current behaviour, as
     the fallback, never the default). 12 cards at 568 × 320 is a
     ~45 px step — a fine touch target; 20 is ~26 px, which is why the
     scrub exists.
   Keyboard: ←/→ move the lift along the fan when the dock has focus;
   Enter acts. Check it doesn't collide with the arrow-peek table
   (`docs/board-ui.md` "Keys").
2. Piles in hand for identical cards, reusing `PileView` with the same
   live/idle tap rule, so a hand of lands is one pile. Only if it drops
   in cleanly; otherwise its own file.
3. The label opens `ZoneViewer` for the hand (a one-liner, `Table`
   already holds the open-zone state by seat name).

Motion: `useBoardMotion` keys hand cards by `data-zone`/card id; a card
flying hand → stack must start from its overlapped position, not the
unoverlapped one — verify with the harness after (1).

Check at 1280 wide with 7 / 12 / 20 cards, 844 × 390 and 568 × 320 with
5 and 12 (`client-visual-check` headless Firefox), and with `--hand-scale`
at 0.5 and 2. Record the treatment in `docs/board-ui.md` "Table layout"
next to the hand-row paragraph, then delete this file.
