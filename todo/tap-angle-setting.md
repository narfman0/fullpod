# Settings: how far a tapped card turns — the current tilt, 45°, or 90°

A tapped card tilts 8° on the board (`board.css` `.bcard.tapped`, 10° for
`.bcard-mini`), chosen so a tapped row keeps its width on a phone. Some
people want the paper feel — a quarter turn — and the middle ground reads
well on a desktop. Make it a preference, three options:

- **Tilt** (as now: 8°, 10° mini) — the default, nothing changes for anyone.
- **45°**
- **90°** — the real thing.

Where: `settings.ts` (the one place preferences live, `docs/board-ui.md`
"Settings"), next to card size; a row of three in `SettingsSheet`, like
Motion. Apply it the way motion is applied: a `data-tap="tilt|45|90"`
attribute on `.game` / `.replay` and CSS rules keyed on it, so the choice
is one attribute, not per-card props. `.bcard.actionable.tapped:active`
composes the same rotation with its scale — keep it in step.

Layout is the real work, not the CSS: at 90° a card's box is still
upright, so the rotated art overlaps its neighbours in a `.card-row` and
the row's height is wrong. Either give the tapped card a wider box (a
wrapper whose width is the card's height at 90°, interpolated at 45°) or
accept overlap on purpose and stagger it. Check every row that shows
tapped cards — battlefield rows, `.bcard-mini` rows on opponents' boards,
the zone sheet — at phone width and at card size 3, in the replay view
too. Record the decision in `docs/board-ui.md` "Settings".
