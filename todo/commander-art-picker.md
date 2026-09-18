# A commander has no art picker: commanders are stored as bare names, so a chosen printing has nowhere to live

Tapping the commander tile in the deckbuilder gives "Remove as commander"
and nothing else — no −/+, no "Choose art". Every mainboard line is a
`DeckCard` (name, count, optional `set_code`/`collector_number`/`image`),
but `Deck.commanders` is `list[str]` (`decks.py`, `models.DeckSave`,
`shapes.Deck`), and the sheet only renders the art row when it finds the
card in `main` (`Deckbuilder.tsx`, `dc && (...)`). The text editor writes
commanders as plain `1 Name` and the parser keeps only the name for a
commander line, so a pasted `(SET) NUM` on the commander is dropped too —
including the printing a bundled precon's `SB:` line names.

Fix: promote commanders to `list[DeckCard]` (count 1), everywhere a deck
is a deck:

- `decks.Deck`: `commanders: list[DeckCard]`; `from_dict` accepts the old
  name-only list (stored decks upgrade on read, no migration); a
  `commander_names` property for the many places that only want names
  (validate, lobby summaries, `DeckStore.list`, which must also read both
  shapes from the store). `parse_decklist` keeps `(SET) NUM` / `[SET:NUM]`
  on commander lines; `canonicalize` adopts the flavor printing for a
  commander as it does for a mainboard line; `to_dck` passes the chosen
  printing on the `SB:` line.
- `routes/decks`: `_fill_printing_images` covers commanders; `DeckSave.
  commanders` is `list[DeckCardIn]` (a bare string still accepted);
  `ParsedDeck.commanders` and `shapes.Deck.commanders` are `list[DeckCard]`.
  `DeckSummary.commanders` stays names.
- Client: `commanders: DeckCard[]` in the builder; the Commander group gets
  the same badge/"Choose art" as a mainboard line; `openPrintings` /
  `choosePrinting` work on either list; `lineText` and the bulk parse keep
  the commander's printing; `useCardReader` reads the commander's chosen
  image too (it only mapped `mainboard`). `make types`.
- Tests for the parse round trip, the old stored shape, the `.dck` line.
  `docs/decks.md` "Printings" records it.
