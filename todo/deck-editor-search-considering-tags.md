# Deck editor: Strengthen and Link Moxfield move into the editor, search becomes a small popup in the main panel, a Considering board, tags on cards

Owner request, 2026-09-20. Five pieces, one editor; the design record is
`docs/decks.md` "Deckbuilder UI".

## 1. Strengthen and Link Moxfield live on the deck edit view only

Today both are buttons on a deck's row in the Decks tab (`Lobby.tsx`,
the row's `✦ Strengthen` → `onEdit(id, {strengthen: true})` and `Link
Moxfield` → `linkMoxfieldDeck`). Move them into the editor
(`Deckbuilder.tsx`), next to ✎ Edit as text: the row keeps Edit, Clone,
Delete and the sync status. `openStrengthen` and the `strengthen` option
on `onEdit` go away with the row button; Link/Unlink Moxfield's prompt
and the per-deck sync result move with the button. "Sync all from
Moxfield" stays on the tab (it is about every linked deck, not one).

## 2. Search in the main panel, small, results in a popup

The editor's left column is a search panel (`db-search`, its own
`search-results` list; on a phone it is the "Search" tab). Replace it
with one small search field at the top of the main panel, above the
curve. Typing pops a little box of results anchored under the field
(the top handful with set badge and mana cost; ⚠ no engine as now);
choosing one adds it to the mainboard and clears the field, Esc or a
click outside closes it. The two-tab phone layout collapses to one; the
empty-deck hint ("Search on the left…") says where search is now. The
existing exact-name-first lookup rule in `Deckbuilder.tsx` ("Sol Ring"
before "Ring Out") stays.

## 3. A Considering board

Moxfield's maybeboard, called **Considering** here: cards you are
thinking about that are not in the deck. Not part of the 100 — the
count, the curve, validation, the `.dck` export, the game's seat deck
and the bracket estimate all ignore it; the text editor writes it as a
`Considering` section after a blank line (parse accepts it; `decks.py`
already skips a `maybeboard` heading, which becomes this section's
alias so a Moxfield-style paste lands in the right place).

- `Deck.considering: list[DeckCard]` (record, `POST /api/decks`, the
  shapes; old records read as empty).
- The editor shows it as its own group below the deck in both views,
  with ⇄ between the boards on a card's sheet (main → considering
  keeps art and count; considering → main is the same add as search).
- Moxfield sync: `moxfield.BOARDS` reads `maybeboard` into
  `considering` — it is not part of the diff a sync reports unless the
  owner wants it to be (say so in the record either way).

## 4. Tags on cards

Moxfield-style tags on a deck line ("ramp", "wincon", "cut?"): free text,
several per card, on the `DeckCard` (`tags: list[str]`, dropped from
`to_dict` when empty so records and bodies stay as they are). Set on the
card's sheet (a chip row with an input; existing tags in the deck are
suggested), shown as small chips in the list view and on the sheet, and
the card view can filter by tag. The text editor keeps them: a line
carries `#tag` suffixes the way Moxfield writes them (`1 Sol Ring (C21)
123 #ramp #cut?`), and parse reads them back — a re-pasted list must not
lose tags. Nothing else reads tags today (not the engine, the pilot or
Strengthen); note that in the record.

## Landing

One change per piece is fine (1 and 2 are the UI move; 3 and 4 touch
the record and the parser and want their own tests in
`tests/test_decks.py` and the client's). `docs/decks.md` "Deckbuilder
UI" and "Import, validation, export" record what is built; the
`web/src/types/openapi.d.ts` regen for the new fields (`make types`).
