# A `Choice` prompt carries each item's card and its sort order, and a long list gets a search box

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).
`CHOOSE_CHOICE` is the engine's generic list question, and
`DecisionRenderer.choice` keeps only the item text:

- **`hintData`** (`Choice.withItem(key, value, sort, hintType,
  hintValue)`): an item's card name (`ChoiceHintType.CARD`) or object id
  (`GAME_OBJECT`) — the replacement-effect order question sets the
  effect's source object on every item, so the Swing client shows the
  card on hover. Ours renders bare text buttons; `_choice_ref` has no id
  or name to link, so the sheet can't open.
- **`sortData`** — an explicit order; we render map order.
- **`searchEnabled`** (default true) and **`subMessage`** —
  `ChoiceCreatureType` is one `withItem` per creature type, ~300 of
  them; the Swing dialog is a searchable list. Ours is ~300 buttons on
  a phone, and ~300 numbered options in a pilot's prompt.
- The "remember answer" special is `todo/remembered-answers.md`.

## What to build

Seat: each choice item gets `id` (short id, for `GAME_OBJECT`) or
`card` (name, for `CARD`) from `hintData`, `sort` from `sortData`;
the decision gets `searchable: true` when `isSearchEnabled()` and the
list is long (say > 12), `sub_message` when set. Bridge: `_choice_ref`
builds the ref from `id`/`card` the way it does for targets; options
sorted by `sort` then text; `decision_meta.searchable`.

Client: a searchable choice renders as a filter input over the buttons
(type "Elf", see Elf); the pilots' prompt for a searchable choice lists
the first N plus "or name any of the <n> others" and `legal()` accepts a
text answer through `choose_action`'s existing `text=` (it already
answers `GAME_CHOOSE_CHOICE` by string). Refs open the card sheet as
every other option does (`board-ui.md` "Decision options link to cards").

A `DecisionRenderer` commit and pin, `bridge_protocol` + tests, the
filter input.
