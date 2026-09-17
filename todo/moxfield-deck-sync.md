# Link Moxfield: sync decklists from "Your decks"

The owner's real decks live on Moxfield; Full Pod's copies go stale the
moment a card is swapped there. Today the refresh is a hand-run detour:
`~/workspace/mtg/sync_decks.py` (Moxfield → `decks/*.txt`), then
`POST /api/decks` with the existing `deck_id` (see `docs/decks.md`). Make
it a button in the lobby's "Your decks" (`web/src/Lobby.tsx`).

## Shape

- A deck can carry a **Moxfield link** (`Deck.source = {"moxfield":
  public_id}` or similar; `decks.py`). Set it at import time — the paste box
  accepts a Moxfield URL, or a new "Link Moxfield deck" action on an
  existing deck — and show it on the deck card.
- **Sync** on a linked deck (and "Sync all" for the list): the server
  fetches `https://api2.moxfield.com/v3/decks/all/{public_id}`, builds the
  paste (mainboard, blank line, commanders — the layout `parse_decklist`
  already reads, keeping `(SET) NUM` so chosen printings survive) and saves
  over the same `deck_id`. `canonicalize()` + `validate()` as on any save.
  Report the diff (cards in / out) in the UI, not just "synced".
- Read-only, public decks only; no Moxfield login/OAuth (their API is not
  public — `sync_decks.py` works with a plain UA header as of 2026-09-17;
  an earlier note recorded a Cloudflare 403, so degrade cleanly: keep the
  old list, surface the error). Rate-limit per user; never sync on page
  load.
- The server does the fetch (browser CORS won't allow it); one
  `moxfield.py` module, no new dependency.

## Not in scope

Writing back to Moxfield; private decks; importing the user's whole
Moxfield collection by account. Both would need their auth.

## Done when

The owner swaps a card on Moxfield, opens fullpod-dev, hits Sync on that
deck, and plays the new list — no scripts. `docs/decks.md` gains a
"Moxfield sync" section; the memory/scripts detour is retired.
