# Decks tab: your decks on top, the AI opponents' decks below, opened read-only and cloned from there; "vs it" goes, "Play it" is "Play"

Owner (2026-09-18): "in the decks tab, lets keep the top section as my
decks, but merge the 'ai opponents' tab in. i want players to open
those decks in a read only type mode, and clone from there. remove 'vs
it' and rename 'play it' to just 'play'."

## What exists

- Two lobby tabs (`web/src/Lobby.tsx`, `docs/board-ui.md` "Lobby"):
  **Decks** (`#decks`: + New deck, Paste a decklist, your deck grid with
  Play / Edit / Delete) and **AI opponents** (`#ai`: the generate box,
  generated decks grouped by bracket, then the precons list with a
  filter and Clone / vs it / Play it). The tab bar shows a count on
  `#ai` (`aiDecks.length + precons.length`).
- Three ways a row acts today, none of them "look at the list":
  - precon **Clone** → `POST /api/decks {precon_id, name}`
    (`routes/decks.py`, "the precon's list as your own deck, to adapt",
    `docs/decks.md`) — but it drops you back in the grid, not in the
    copy;
  - precon **vs it** and the whole AI-deck row → the wizard with that
    deck as an opponent (`onNewGame({opponents:[…]})`);
  - precon **Play it** → the wizard with that deck as your seat.
- The wizard already covers "against it" without the lobby's help:
  its Opponents step picks a specific precon or a generated deck
  (`NewGame.tsx` `PreconPicker`, `picking.what: "precon" | "ai_deck"`;
  `docs/game-runtime.md`).
- `Deckbuilder` (`web/src/Deckbuilder.tsx`) opens by `deckId` only —
  `getDeck` → `mainboard`, `commanders`, validation, token art — and
  every control edits. There is no read-only rendering of a list.
- Records: `GET /api/ai-decks/{id}` returns `AIDeckRecord` with `cards:
  list[DeckCard]` (`shapes.py`); precons have only the list row
  (`Precon`: name, commanders, set, released, strategy, colors,
  card_count) — no single-precon GET; `PreconStore.get` returns
  `{name, strategy, cards}` with cards as decklist lines, which the
  clone path already parses with `parse_decklist`.
- Deck generation is leaving the player path
  (`todo/golden-decks-authoring-pipeline.md`); the generate box is
  that task's to remove, not this one's.

## What to build

1. **One Decks tab.** Delete the `ai` tab (`Tab`, `TABS`, `isTab`, the
   count badge); `#ai` in the URL lands on `#decks` so old links and a
   stale `localStorage` `fullpod.lobbyTab` keep working. The panel is,
   top to bottom: the actions row and paste box as now; **Your decks**
   (the grid, unchanged: Play / Edit / Delete); then the sections that
   were the other tab — Generated decks by bracket (with the generate
   box and the lock note, moved verbatim until the pipeline task takes
   them out) and Precons with its filter. Section headings make the
   split visible; an empty "Your decks" keeps its "No decks yet" line
   so a new player still sees where their own go.
2. **Open read-only.** Tapping a precon or generated-deck row opens
   the deck in the deckbuilder screen in a **view** mode: name,
   commander(s), the card panel (cards or list view, the same tiles),
   the bracket estimate and validation warnings — and no search
   panel, no bulk edit, no card sheet controls that change the list,
   no Save. `Deckbuilder` takes a `source` instead of `deckId`:
   `{kind:"deck", deck_id} | {kind:"precon", precon_id} |
   {kind:"ai_deck", deck_id}`; the first is today's editor, the other
   two are the view. `App.tsx`'s `view.screen === "deckbuilder"`
   carries the source. Needs one endpoint: `GET
   /api/precons/{precon_id}` returning the precon as a `Deck`-shaped
   record (mainboard as `DeckCard`s, commanders, validation — the
   same parse the clone path does; strategy comes along, the view
   shows it under the name). Generated decks read
   `GET /api/ai-decks/{id}` (`cards`, `archetype`, bracket).
3. **The view's two buttons.** **Clone** — `POST /api/decks
   {precon_id}` as today, plus the same for a generated deck
   (`{ai_deck_id}` on `DeckSave`, the record's `cards` as the list,
   name "<name> (copy)") — and then the builder *reopens as the copy
   in edit mode* rather than bouncing to the grid: "clone from there"
   means you are looking at your own deck the moment you press it.
   **Play** — the wizard with this deck as your seat
   (`seat: {kind:"precon"|…}`; a generated deck as a seat needs a
   `SeatChoice` kind and `GameCreate` field if the server lacks one —
   check `routes/games.py` before assuming). "vs it" is gone from
   the lobby and from the view: playing *against* a deck is the
   wizard's Opponents step, which already lists both kinds.
4. **Rows lose their buttons.** Precon rows: the whole row opens the
   view (title = strategy stays); no Clone / vs it / Play it on the
   row. Generated-deck rows: the row opens the view instead of the
   wizard; the × delete stays. So a row has one gesture — open — and
   what you can do with a deck is on the deck.
5. **Docs and references.** `docs/board-ui.md` "Lobby" (tab list,
   `#play|#decks|#history…`, the AI opponents bullet), `docs/decks.md`
   (view mode, the new GET, the ai_deck clone), `docs/game-runtime.md`
   ("precon 'vs it / Play it' open the wizard pre-filled"),
   `todo/golden-opponents.md` ("a 'Golden' group at the top of the AI
   opponents tab" → the Decks tab's opponents section).

## Verify

- `make check`; the lobby at phone width — three sections scroll as
  one panel, the precon filter still narrows only its section.
- A precon: row → view → Clone → editing "<name> (copy)" → Close →
  it is in Your decks. Row → view → Play → the wizard with it in your
  seat. Same for a generated deck. Old `#ai` link → Decks.
- Nothing in the view mutates: no `saveDeck` call reachable from it
  (a test on `Deckbuilder` with a `precon` source asserting the search
  panel and Save are absent).
