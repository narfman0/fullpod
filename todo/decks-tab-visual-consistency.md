# Decks tab: one visual vocabulary with the rest of the lobby — link colour, name line, commander star, secondary buttons, heading rhythm

From a four-lens UX review of the Decks tab (2026-09-20), the visual slice.
Siblings: `decks-tab-keyboard-and-screen-reader.md`,
`decks-tab-hierarchy-and-copy.md`, `decks-tab-import-and-load-errors.md`,
`decks-tab-remove-opponent-deck.md`.

## Findings (ranked)

1. **The Moxfield link inside a deck card is browser-default blue.** The
   `<a href=…>Moxfield</a>` in the card meta has no matching rule —
   `app.css` styles only `a.link`, the footer resets its own anchors — so it
   renders #0000EE / visited purple on the warm dark palette. The
   deckbuilder's "Moxfield ↗" has the same gap. Change: a global
   `a { color: var(--accent-ink) }` in `app.css`, or `className="link"` on
   both anchors. Small; the most visible pure-colour bug on the tab.

2. **The card's name line composes the pips differently from every other
   row.** `.deck-card-name` is inline text, so the 12px dots sit on the
   baseline of a 1.05rem 600-weight name; `.ai-deck-name` and
   `.picker-name` are `display:flex; gap:8px; align-items:center`. Change:
   the same flex declaration plus `flex-wrap: wrap` on `.deck-card-name`.
   Small.

3. **The ★ commander marker is muted text here but accent in the builder**
   (`.cmd-star` in `deckbuilder.css`); the wizard shows it for precons and
   omits it for your decks. Change: move `.cmd-star` to `app.css` and wrap
   the star with it in all listings, including the picker's "Yours" rows.
   Small.

4. **Secondary buttons differ in variant between Play and Decks.** Play pairs
   `primary` with `ghost`; Decks pairs `primary` with the default filled
   button for "Paste a decklist" and "Sync all". Change: `ghost` on the two
   Decks secondaries. Small.

5. **Three near-identical uppercase muted labels and no owned vertical
   rhythm.** `.decks-title` (0.8rem, 0.1em) sets no margins so spacing
   falls to the h2 default; the bracket headings are `.zone-label` (0.7rem,
   0.08em), too close to read as a level below; the deckbuilder's
   `.type-group h3` is a third variant. Change: `.decks-title { margin:
   22px 0 8px }`, and a hairline `border-bottom` on the bracket labels so
   the level is visible. Small.

6. **Your decks and everyone else's decks use two vocabularies for the same
   information.** Cards (14px padding, 1.05rem name) above rows (8px 12px,
   body-size name, the same "★ commander · meta" line); `.precon` and
   `.ai-deck` are the same rule written twice, and the precon markup reuses
   `.ai-deck-*` classes inside a differently named wrapper. The card/row
   split is documented as the ownership signal (`docs/board-ui.md`) and
   should stay; unify the scale instead: `.deck-card-name` at 1rem, one
   `.deck-row` class for the two read-only kinds. Small.

7. **Centred Play/Edit is a dissent, recorded, not a task.** The owner asked
   for the card's buttons centred and bottom-aligned (landed 2026-09-20).
   The visual reviewer notes every other action strip in the lobby is
   left- or right-aligned and only empty/"more" states are centred, and
   would use `justify-content: flex-start`. The bottom alignment and the
   glyph stretching to the row's height are agreed good. On a phone the
   grow rule `.deck-card-actions button { flex: 1 1 auto }` also widens the
   pencil into a half-width framed box; scope it to `button:not(.glyph)` if
   that reads wrong on a device.

## Already good

Surfaces, 1px `--line` borders, 10px radius and the 8/12/14px padding
rhythm match History, Spectate, People and the tables list, so the cards
belong; the accent is used sparingly and consistently; bracket grouping
with a `zone-label` mirrors the wizard's Opponents step.
