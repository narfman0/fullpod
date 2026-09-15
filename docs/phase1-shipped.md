# Phase 1 shipped (2026-09-14)

The full product loop works: **build or import a deck (Moxfield-style) → save →
start a rules-enforced game with your deck → play it on a visual board against a
Haiku AI pilot**, ~22s to first decision.

## What was built
- **Card service** (`card_data.py`): reads the user's existing 35k-card
  `~/workspace/mtg/oracle-cards.jsonl` into a SQLite+FTS index (sub-second
  build, sub-ms search). Serves `/api/cards/search` + `/api/cards/by-name`.
  Stores set/collector for .dck export and image_uris for the board.
- **Decks** (`decks.py`, `/api/decks`): parse pasted lists (Arena/MTGO/plain,
  incl. the user's Moxfield `.txt` format), validate (commander color identity,
  100-card, unresolved names), persist to `~/.fullpod/decks`, export to XMage
  `.dck`. The user's 8 real decks auto-import at startup.
- **Deckbuilder UI** (`Deckbuilder.tsx`): card search with images, add/remove,
  commander slot, color pips, grouped decklist, save, Save & Play.
- **Lobby** (`Lobby.tsx`): deck grid, new/paste/edit/delete, quick game.
- **Visual board** (`Board.tsx`): both players' life, your hand and both
  battlefields with real card images (hotlinked Scryfall via the card service),
  tapped state, active-player highlight. Text fallback when an image fails
  (legal posture: never bundle art).
- **Seating UX** (`GameView.tsx`): spinner + live "setting up…" status from
  engine messages during the ~22s, then the board.
- **Play with your deck**: lobby/deckbuilder pass `deck_id`; the driver writes
  your `.dck` for the human seat.

## Sharp bugs found & fixed (the startup regression saga)
The custom-deck path regressed startup to 2-4 min. Root causes, in order found:
1. **AI pilot `--table-id` never registered** — I added the *usage* but the
   arg registration didn't land, so the pilot crashed on startup
   (AttributeError), the AI never seated, and the table hung until timeout.
2. **Username collisions** — leftover pilots from killed games shared the
   username "Haiku Rival" and kicked each other. Fixed with per-game unique
   XMage usernames (`You-<gid>` / `AI-<gid>`) mapped to clean display labels.
3. **THE real one — deck never loaded.** `to_dck` emitted plain `1 Abrade`,
   but XMage's parser requires `1 [SET:NUM] Abrade`. Added set/collector to the
   card index and the bracket form to export.
4. **Printing mismatch** — Scryfall picks the newest printing (e.g. Abrade
   `SOC:234`), which XMage's DB often lacks, and XMage resolves cards strictly
   by (set, number) with no name fallback → "Card not found". Fixed with a
   bridge patch: resolve each deck line by NAME via XMage's CardRepository.

All four are documented in engine/README.md (the spike-side patches survive a
re-clone only if reapplied).

## Not done (next)
Animations/motion, undo (bridge patch scoped), 3-4 player pods, AI deck
registry/gameplans, auto-bracketing, accounts, warm-pool startup (#3, ~22s→single
digits). Board only updates on the human's priority (fine for v1). Deckbuilder
validation is commander-lite (no full banlist/Game Changers yet).
