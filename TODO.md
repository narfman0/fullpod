# Full Pod — TODO

## Deckbuilder: mana curve + bracket estimate
Add to the deckbuilder (`web/src/Deckbuilder.tsx`), Moxfield-style:

- **Mana curve** — histogram of nonland cards by CMC (0,1,2,3,4,5,6,7+).
  Data is already available: the card index stores `cmc` and `type_line`
  (skip cards whose type_line contains "Land"). Can compute client-side from
  the deckbuilder's `cardInfo` map, or server-side for consistency.

- **Commander bracket estimate (WotC brackets 1–5)** — primary signal is the
  count of Game Changers in the deck.
  - **Key find:** the Scryfall oracle data already has a `game_changer: true`
    boolean per card (verified: Rhystic Study → true, Sol Ring → false). So
    store that flag in the card index (`card_data.py`) instead of hardcoding
    the ~48-card list — it stays current with the user's `sync_cards.py`.
  - v1 heuristic (from the plan's bracket research): 0 GC → likely 1–2,
    1–3 GC → bracket 3 (Upgraded, max 3 GC), 4+ GC → bracket 4+. Refine later
    with mass-land-denial / extra-turn-chain / early-2-card-combo detection
    (Commander Spellbook data) per the official beta framework.
  - Suggested shape: a server module `brackets.py` (Game Changers count from
    the index flag + heuristics), surfaced in `validate()` and/or a
    `POST /api/decks/estimate` endpoint the builder calls (debounced) so the
    bracket + curve update live as you edit. Add unit tests.

## Game lifecycle: abort / orphan processes
"Leave game" in the client doesn't stop the game: the observer, AI pilot and
both bridge JVMs keep running (and the pilot keeps making paid LLM calls)
until the server exits. Add `DELETE /api/games/{id}` (or abort on last
websocket disconnect after a grace period) that runs `XMageGame._cleanup`, and
have the lobby's Leave button call it. Also worth a startup sweep of stale
`ObserverMain`/`magebench.pilot`/`BridgeClient` processes from a crashed server.

## (backlog — from docs/phase1-shipped.md)
- Animations / motion polish on the board.
- Undo (needs the bridge rollback patch scoped in the integration notes).
- Board updates only on the human's priority — stream continuous updates.
- Fuller deck validation (banlist, singleton beyond basics).
- Warm-pool startup (#3): ~22s → single digits.
- 3–4 player pods; AI deck registry + generated gameplans.
