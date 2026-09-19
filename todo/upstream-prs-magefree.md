# Upstream PRs to magefree/mage

Investigated 2026-09-17; the sort is in `docs/engine-fork.md` "What could
go upstream". The blockable-attackers hint turned out not worth carrying
(the engine's next question already narrows attackers) and was dropped
from the fork instead. Next in order, none opened yet (say so): the six
`LinkedHashMap` swaps, the HumanPlayer response-window race with a Java 8
test, then a conversation about a per-game seed.

## Prepared, not opened

Branches on our fork, each one card and its test on top of `magefree/master`
(`docs/engine-fork.md` "Card implementations"). Open them one at a time, in
XMage's PR form; a merged one comes off `fullpod` at the next refresh.

- `upstream/ichor-elixir` — [MOC] Implement Ichor Elixir (+ planar rolls a
  player may choose to ignore, in `PlayerImpl`).
- `upstream/zinnia-valleys-voice` — [BLC] Implement Zinnia, Valley's Voice
  (+ `GainOffspringAbilityEffect` and a delayed-trigger path on
  `OffspringAbility`).
- `upstream/winter-cynical-opportunist` — [DSC] Implement Winter, Cynical
  Opportunist (card and test only).
- `upstream/aminatou-veil-piercer` — [DSC] Implement Aminatou, Veil Piercer
  (+ a `game.applyEffects()` on drawing a card, so an ability granted to
  cards in hand survives the draw; the one an upstream reviewer will
  question). Two commits, the second trimming the first: squash on opening.
