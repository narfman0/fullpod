# Card size: the overall multiplier as now, plus one each for my hand, my battlefield and the opponents' tiles

The settings sheet has one card-size slider (`cardScale`, 0.75–3, in
`settings.ts`; `--card-scale` on `.game` / `.replay`, and every `.bcard`
face is its base size times it — `board.css` "Card size on the board").
One number for three very different rows: the hand you read, the
battlefield you play on, and the opponents' minis you glance at. Owner
(2026-09-17): "for card size, make an overall multiplier as it is now,
but add multipliers for individual items as well: my hand, the open
battlemat, and opponents stuff. (everything should have a distinct
multiplier local to this client)."

Wanted, in `SettingsSheet` under Card size: the overall slider stays,
and under it three more — **Hand**, **My battlefield**, **Opponents** —
each a multiplier on top of the overall one (default 1, the same 0.25
steps, say 0.5–2), so a player who wants a big hand and small opponent
tiles sets 2 / 1 / 0.75 and the overall slider still scales everything
together. Per browser like every other setting (`settings.ts`:
`handScale`, `boardScale`, `ringScale`, validated on load like
`cardScale`).

In CSS it is three more variables next to `--card-scale`, set on
`.game` / `.replay` from the sheet: `.hand-dock { --area-scale:
var(--hand-scale) }`, `.my-board`, `.focus-board` (the open battlemat)
and `.ring .seat` likewise, and the face rule multiplies both
(`calc(36px * var(--card-scale) * var(--area-scale, 1))`). The ring
tile's fixed lines (`--mini-w` / `--mini-h`,
`todo/ring-tiles-consistent-size.md` once landed) follow the same
variables, so a larger opponents multiplier means taller tiles, not more
cut thumbs. The zone piles and command slot beside a board scale with
their board or stay put — decide and say which in `docs/board-ui.md`
"Settings". Check 390, 844 × 390 and 1440 px at the extremes (hand 2 ×
overall 3 must still scroll, not overflow the grid).
