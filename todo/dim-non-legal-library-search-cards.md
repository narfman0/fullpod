# Library search: show the rest of the deck, dimmed, around the legal options

Split off `todo/highlight-valid-tutor-targets.md` once its actual bug was
found and fixed (`pin/2026-09-18c`, `docs/engine.md` "A typed library
search only offers what's legal"): a creature-only tutor (Worldly Tutor)
was offering every land in the library too, because
`DecisionRenderer.target()` fell back to "everything in the zone is
legal" instead of reading the legal subset the engine had already
computed. That's fixed and tested (`GameHostTest.worldlyTutorOnlyOffersCreatures`,
report `7b2f2ef77e`) — the option list a library search sends the client
is now exactly the legal cards, no more, no less.

What's left is the other half of the original playtester feedback
(Matt, 2026-09-18): "I like the idea of showing all of the contents of
your library when you are tutoring for something, but the game should
automatically highlight in some way the valid targets of your tutor. So
if you're tutoring for a forest, it should highlight all the forests
while also still allowing you to see the contents of your library."
That's a real UI feature on top of the now-correct option list, not a
bug fix — a search decision today only ever shows the legal options; it
never shows the illegal rest of the library at all.

## What's already there to build on

The client fetches the full decklist for the seat's own deck via
`getDeck(deckId)` (`web/src/game/useCardReader.ts`, `d.mainboard`) for
chosen-printing art — the same call could source "what my deck contains"
for this. What's still missing:

- **No zone on a decision option.** `bridge_protocol._choice_ref`
  (server) and `OptionRef` (client) carry a `kind` derived from
  `action`/`choice_type`/`target_type`, but nothing says *which zone*
  this "card" target is being picked from. A library search, a
  graveyard search, and a hand discard all render as `ref.kind ===
  "card"` today — indistinguishable client-side. Showing "the rest of
  the deck" only makes sense for a library search (graveyard and hand
  contents are already fully visible zones); some way to tell them apart
  needs to reach the client — a new field is the likely shape, from
  `DecisionRenderer.target()` down through `options_for`/`decision_meta`
  to `DecisionRequest`.
- **"The rest of the library" has to be inferred, not fetched.** Nothing
  hands the client "what's still in the library" directly — it would be
  the deck's full mainboard multiset minus every card of yours already
  visible elsewhere (hand, battlefield, graveyard, exile — all present
  in `board`). Commander/companion zones, revealed-then-returned cards,
  and duplicate names need care; get this wrong and a card shows up
  twice or not at all in the "rest of the library" list.
- **Render:** once both of the above exist, `ButtonPanel`/`ActionBar`'s
  library-search case shows the legal options as now (tappable) plus the
  inferred rest of the library (dimmed, not a control) around them —
  `docs/board-ui.md` "Decision options link to cards" already has the
  card-sheet-on-tap wiring these could reuse for "read but don't answer".
