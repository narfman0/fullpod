# The blockers bar names every creature that can't block, one sentence each, so a token board against a flyer pushes the battlefield off the screen

Report `34777ca4a1` (matt, 2026-09-27, game `208104087c7d`, T42 declare
blockers): "If I have a large number of creatures that cannot block an
attacker the screen fills up with 'x creature cannot block y attacker' and
I can't see the battlefield any longer to be able to select a blocker that
actually can block the attacker". Expected: "I should still be able to
see the battlefield. Maybe we could truncate the text if it gets long
enough to expand the info bar to fill up the screen".

## What the capture shows

Ayli's Vilis, Broker of Blood (flying) attacks. The `blockers` decision
offers 62 `blocker` options; 61 carry `can_block: []` with `block_reason:
"can't block Vilis, Broker of Blood (flying)"` (the Plant tokens and the
rest of a landfall board), one can block. The board dims the 61 correctly
(`docs/board-ui.md` "Blocking: only the blocks the rules allow",
2026-09-23) — and the bar then says why for each of them.

## Cause (product, web only)

`web/src/game/DecisionPanel.tsx` ~lines 301–311 renders `cantBlock`
(`useDecision.ts` ~line 245, one entry per blocker with no legal
attacker) as an inline run of `<name> <reason>` spans joined by commas —
here the same sentence 61 times. The bar has no cap on its height, so it
grows to the text and the battlefield scrolls out from under it. The
design record's "the bar names it with its reason" was written for a
handful of creatures.

## Fix

- Group by reason and count: "61 creatures can't block Vilis, Broker of
  Blood (flying)", or names up to three then "and 58 more" — the dimmed
  cards on the board are the list; the bar's job is the why, once.
  Distinct reasons stay distinct lines ("can't block any attacker" beside
  the flyer's).
- A backstop the design should have had: the decision bar has a maximum
  height (a couple of lines) and clips or scrolls inside it, so no
  message from any decision kind can hide the board. `shortBlocks`
  (menace) is bounded by attackers but goes under the same cap.
- Optional: the reason on the dimmed card itself (the card sheet, or the
  hover/hold reader) so the per-creature answer is still one tap away.

Lane: product.

## Verify

Free practice: a board of many tokens against a flyer at declare blockers
— the bar is one or two lines, the battlefield stays where it was, the
one legal blocker is tappable. Then the reporter's replay
(`/#replay/208104087c7d?at=3934&pov=You`).
