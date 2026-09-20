# Decks tab: opponent and precon rows open from a keyboard, pips and fields have names, results are announced

From a four-lens UX review of the Decks tab (2026-09-20; hierarchy, mobile
and accessibility, first-run copy, visual consistency). This file is the
accessibility slice; nothing here changes what the tab does, only whether
everyone can do it. Sibling files: `decks-tab-hierarchy-and-copy.md`,
`decks-tab-visual-consistency.md`, `decks-tab-import-and-load-errors.md`,
`decks-tab-remove-opponent-deck.md`.

## Findings (ranked)

1. **Opponent decks and precons cannot be opened without a mouse.** The tap
   surface is `<div className="ai-deck-main" onClick=…>` with no role,
   tabIndex or key handler (`web/src/Lobby.tsx`, the `ai-deck-main` divs in
   the opponent and precon lists; `.ai-deck-main { cursor: pointer }` is the
   only cue). Tab skips from one row's × straight to the next row's ×; a
   screen reader hears plain text. The same pattern is in the Play tab's
   `recent-game` rows and the owner alerts, so one fix pattern covers three
   sites. Change: a `<button type="button" className="ai-deck-main">` with
   the button chrome reset — the wizard's `.picker-row` in `DeckList.tsx`
   already does exactly this for the same content. Medium.

2. **Mana pips are colour-only.** `Pips` (`web/src/DeckList.tsx`) renders
   empty 12px spans coloured by `COLORS`; R/G are a red/green pair, B/W are
   grey vs cream, and a screen reader hears nothing (WCAG 1.4.1, 1.1.1).
   Change: `role="img"` and `aria-label="Colors: W U …"` on the wrapper,
   and the letter inside each pip — the board's `.pip` in `app.css` already
   has `color: #221; font-weight: 700` for that; `.pip-sm` needs a ~0.6rem
   font. Small.

3. **Hover-only affordances are lost on touch.** `title="Open this deck"`,
   the precon `title={p.strategy}`, Sync's "Re-read this list from
   Moxfield" and the Edit glyph's title are the only explanations of what a
   tap does, and none show on a phone. The blurb "Tap one to read it, clone
   it or play it" carries this for opponent decks; precons have no line at
   all. Change: end each read-only row with a small framed chevron/open
   glyph (the same framed-glyph idiom Edit uses) so all three sections share
   one signal, and one helper line under the Precons heading. Small.

4. **Every text field is labelled by placeholder only.** "Deck name", the
   paste textarea and "Filter precons…" have no `<label>` or `aria-label`
   (WCAG 3.3.2); the History tab already does it right with
   `aria-label="Search your games"`. Change: `aria-label` on the three
   fields and `type="search"` on the filter so phones show a clear button
   and the right keyboard. Small.

5. **Async outcomes are not announced.** Sync disables buttons and swaps one
   label to "Syncing…", then `SyncResult` appears under the card and
   `pasteError` under the textarea, all silently. Change: `aria-live="polite"`
   on `.deck-sync` and `role="alert"` on the two `gen-error` spans, as
   `Chat.tsx` and `share.tsx` already do. Small.

6. **The × on an AI deck has a poor accessible name and a small target.** Its
   name is "times, button"; `button.x { padding: 4px 8px }` is ~27px wide,
   8px from a full-width tap surface. Change: `aria-label="Remove this
   opponent deck"`, `min-width: 40px`. (Confirm and ownership are in
   `decks-tab-remove-opponent-deck.md`.) Small.

## Already fine, do not re-fix

Muted text on the surfaces measures ~5.6:1 to 6:1 (AA at the phone's 14px
base); buttons keep the default focus ring; headings run h1 → h2 in order;
the grid collapses to one column and the paste box drops its 480px cap on
a phone; inputs are `max(16px, 1em)` so iOS does not zoom; bracket is text,
not colour.
