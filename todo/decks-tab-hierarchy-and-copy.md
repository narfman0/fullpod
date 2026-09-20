# Decks tab: Play is the one primary, import says "Moxfield link" up front, the empty state points at precons, brackets are explained

From a four-lens UX review of the Decks tab (2026-09-20). This is the
information-architecture and copy slice. Siblings:
`decks-tab-keyboard-and-screen-reader.md`, `decks-tab-visual-consistency.md`,
`decks-tab-import-and-load-errors.md`, `decks-tab-remove-opponent-deck.md`.
The trademark check passed: no "MTG"/"Magic" anywhere on the tab.

## Findings (ranked)

1. **The first screenful is an authoring toolbar with the page's only
   top-level primary.** `+ New deck` (primary), `Paste a decklist` and `Sync
   all from Moxfield` sit above the `Your decks` heading, so the page says
   "make a deck" while the returning player's task is "play my deck"; every
   card then has its own Play primary, two competing primary tiers on one
   screen. Change: move New deck / Paste into the `Your decks` heading row
   as plain (ghost) buttons, right-aligned; make New deck primary only when
   `decks.length === 0`. Small.

2. **The import most players will use — a Moxfield link — hides behind
   "Paste a decklist".** The link ability is revealed only by the textarea
   placeholder and a helper line *below* the box, once it is open; that
   helper also names "Sync", a button that does not exist until a linked
   deck does; and the Deck name input vanishes the moment the paste looks
   like a link, a layout shift that reads as a glitch. Change: label the
   button "Import a deck"; put one hint *above* the textarea: "One card per
   line (`1 Sol Ring`). Put your commander last, after a blank line — a
   Moxfield export is already in this shape. Or paste a Moxfield deck link
   and the deck stays linked; a Sync button on its card pulls in later
   changes." Keep the name field mounted but disabled ("Named by
   Moxfield"). The commander-last rule is the one format rule that matters
   (`parse_decklist` in `server/src/fullpod_server/decks.py`): a plain list
   with the commander first validates and silently gets the wrong
   commander. Small.

3. **The empty state hides the two free paths.** "No decks yet — create or
   paste one to get started." says nothing about the 143 precons below,
   each playable now and clonable, and the tab badge disappears at zero so
   nothing hints there is content below the fold. Change: "No decks yet.
   Build one with + New deck, paste a list or a Moxfield link — or skip
   ahead: every precon below plays as it comes, and opening one lets you
   clone it into your decks." Small.

4. **The paste box opens above the heading its result lands under.** Change:
   render it directly under `Your decks`. Small.

5. **"Opponent decks" renders its heading and blurb when the registry is
   empty, sits between the player's decks and the precons, and is
   misnamed.** Today the registry holds one golden deck, so a newcomer
   scrolls a near-empty section to reach the precons — the one section they
   can play from at once. These decks also open with a Play button for
   *your* seat, and precons are equally opponents in the wizard. Change:
   gate the whole section on `byBracket.length > 0`; rename to "Curated
   decks" (matching `docs/golden-decks.md`) with a blurb that says they play
   from either side. Small.

6. **"Precons" has a heading and a filter but no sentence, and raw set
   codes.** "★ Kianne & Zimone · DSC 2024" means nothing to a newcomer; the
   strategy line is a hover-only `title`. Change: heading "Preconstructed
   decks · 143", helper "Ready-made decks as sold. Open one to read it,
   clone it into your decks, or play it as it is.", and `strategy` as a
   second meta line instead of a tooltip. Small.

7. **"Bracket" is never explained and appears in three shapes.** A card says
   "bracket 3 (Upgraded)", a group says "Bracket 3 · Upgraded · 4" (the
   trailing count reads like another figure), a row says "est. bracket 4"
   with no hint why it differs from its group; the editor has hover
   reasons, the lobby none. Change: one `title` on every mention
   ("Commander bracket — a rough power level from 1 (casual) to 5
   (competitive), estimated from the list"); group label "Bracket 3 ·
   Upgraded — 4 decks"; "estimated bracket 4 by today's rules" on the
   mismatch. `BRACKETS` is duplicated in `NewGame.tsx`; share it. Small.

8. **Section headings do not separate the sections, and counts are
   uneven.** `.decks-title` has no margin of its own and is the same faint
   label used on the Play tab; `Precons · 143` counts, `Your decks` and
   `Opponent decks` do not. Change: `.decks-title { margin: 22px 0 8px }`
   (first-child 0) and `<Name> · n` on all three. Small. (Rhythm details in
   `decks-tab-visual-consistency.md`.)

9. **"Sync all" scatters its results across the grid** with nothing near the
   button summarising the run, and stale per-card diffs look like fresh
   ones. Two reviewers split on this: one wants a one-line roll-up ("Synced
   4 · 2 changed · 1 failed") and clearing stale results at the start of a
   run; the other would leave it until linked-deck counts grow. Owner's
   call. Small.

## Bigger option, not in this file's scope

One filter under the toolbar that narrows all three sections, with
Opponent decks and Precons collapsed by default (count in the title,
expanding when the filter is non-empty). The wizard's `DeckList` already
runs "one filter over all of it". The tab is otherwise 150-odd rows on a
phone, with a filter that reaches only a third of it. Medium; own file
when picked up.

## Already good

Folding AI decks and precons into one panel with one gesture (tap to open,
Clone/Play in the read-only view) is the right shape and documented as
deliberate; pruning the card to Play / Edit / Sync and pushing Strengthen,
Link and Delete into the editor was correct; the `reason()` unwrapping and
the server's Moxfield error copy are good; `SyncResult`'s "+1 Sol Ring,
−1 Arcane Signet" is the right level of detail.
