# Decks tab: a failed load must not read as "no decks", and a paste import must not be re-pressable into a duplicate

From a four-lens UX review of the Decks tab (2026-09-20), the one slice with
behaviour rather than presentation. Siblings:
`decks-tab-keyboard-and-screen-reader.md`, `decks-tab-hierarchy-and-copy.md`,
`decks-tab-visual-consistency.md`, `decks-tab-remove-opponent-deck.md`.

## Findings

1. **A failed load reads as an empty shelf.** `refresh()` in
   `web/src/Lobby.tsx` has no catch on `listDecks` / `listAIDecks` /
   `listPrecons`, so an expired session or a restarting server leaves
   `decks` empty and the tab shows "No decks yet" as fact. Change: a
   `loadError` line above the grid ("Couldn't load your decks — reload the
   page."), and the empty-state copy only when the load succeeded. Medium.

2. **A successful import can report as a failure and invite a duplicate.**
   `importPaste` does `saveDeck` → `await refresh()` → `onEdit` inside one
   `try`; if `refresh` rejects after the save succeeded, the box stays open
   with the refresh error as `pasteError`, and pressing Import again
   creates a second deck. Change: call `onEdit(d.deck_id)` right after
   `saveDeck`; let `refresh()` run un-awaited with its own catch. Medium.

3. **Import succeeds silently into a deck called "Pasted deck".** The name
   field defaults to "Pasted deck" while the server's own fallback is
   "Imported deck", two names for one default; validation warnings from the
   import are visible only if the user notices the editor header. Change:
   default the name field to empty with placeholder "Deck name (your
   commander's, if left blank)", have the paste route name the deck after
   `commanders[0]`, and open the editor with a one-line flash ("Imported ·
   100 cards" / "Imported · check 2 warnings"). Medium.
