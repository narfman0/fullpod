# Plays from the graveyard and exile are real plays: flashback, escape, adventures and impulse draws say where from, what they cost, and light the card

Found by the engine-vs-product pass (2026-09-18). `getPlayableObjects`
includes a card castable from the graveyard (flashback, escape, unearth,
Muldrotha) or exile (an adventure's creature half, foretell, an impulse
draw's "you may play it this turn", Prosper's, a cascade pile), and
`DecisionRenderer.select` offers it — but `from` is set only for the
library top and the command zone, and a card that is not in hand, on the
stack or in the library takes the "activate" branch: `action: activate`,
no `mana_cost`, and `playable_abilities` that `_choice_label` never
reads. The person sees "Bonecrusher Giant (activate)". The client lights
only hand, battlefield and command-zone cards (`useDecision.visible`), so
the option is a loose button under the action bar and the card in the
graveyard or exile viewer is unlit. Pilots read the same label, so a
model has to guess that "Snapcaster's flashback target (activate)" is a
cast.

## What to build

- **Renderer**: `from: graveyard | exile` on a choice whose object is in
  that zone; `action: cast` when `stats.hasCast()` (the adventure, a
  flashback), `land` for a land playable from there, `activate`
  otherwise; the cost when the engine can say it (the alternative cost's
  text is in `playable_abilities` — "Flashback {1}{U}", "Escape—{2}{B}{B},
  Exile five other cards" — carry the first as `ability` the way a mana
  prompt does). A `Views` card in the graveyard or exile is flagged
  `playable: true` like a hand card is.
- **Bridge**: the label reads "Snapcaster Mage (cast · Flashback {1}{U}
  · from graveyard)"; the ref names the card so the sheet opens.
- **Client**: `visible.ids` includes the seat's own graveyard and exile;
  the closed-zone pile shows a lit count and the viewer lights the
  card; a tap plays it. The hand's "playable" glow rule applies
  unchanged.
- **Goldens**: a scenario golden with a flashback spell and an adventure
  creature (`--prefer`), asserting the label and `from`.
- Record in `docs/board-ui.md` "Closed zones" and `docs/engine.md`;
  add a `from` row to `docs/engine-ui-surface.md` (`canPlayObjects`).
