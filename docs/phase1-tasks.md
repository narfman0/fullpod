# Phase 1 — "playable next time" task list

Goal: sit down and (1) build/import a deck like Moxfield, (2) save it,
(3) start a game with *your* deck, (4) play it on a visual board against the
Haiku AI. Driving all of these to completion this session.

Status legend: [ ] todo · [~] in progress · [x] done

**ALL SHIPPED (2026-09-14).** Full flow works end to end: build/import a deck →
save → start a game with YOUR deck → play on a visual board vs Haiku AI, ~22s
startup. Backend: 40 tests green. See docs/phase1-shipped.md for the details
and the sharp bugs found along the way.

## Data sources (reuse the user's existing setup)
- `~/workspace/mtg/oracle-cards.jsonl` — 38,740 cards, full fields
  (image_uris, legalities, color_identity, cmc, type_line). Managed by the
  user's `sync_cards.py`; we read it, never rewrite it.
- `~/workspace/mtg/decks/*.txt` — the user's real Commander decks, Moxfield-
  synced, `<count> <name>` mainboard + blank line + commander(s). Import as
  playable decks. See [[mtg-commander-project]].

## Foundation
- [x] **T1 — Card data service.** Read the existing oracle-cards.jsonl into a
  local SQLite index (FTS search). API: `GET /api/cards/search?q=`,
  `GET /api/cards/{id|name}`. Card images via Scryfall `image_uris`
  (hotlinked, per their terms). Color identity + legalities + type/CMC.
- [x] **T2 — Deck storage.** `POST/GET/DELETE /api/decks`; persist to
  `~/.fullpod/decks/*.json`. Parse pasted decklists (Arena/MTGO/plain) and
  resolve names against the card index. Export to XMage `.dck`.

## Deckbuilding (Moxfield-style)
- [x] **T3 — Deckbuilder UI.** Card search with results + images, add/remove,
  commander slot, mana curve + color breakdown, deck list grouped by type,
  save/name decks, paste-import. Basic Commander validation (100 cards,
  singleton, color identity, banlist-lite).

## Play with your deck
- [x] **T4 — Deck picker + wiring.** Lobby lists saved decks; chosen deck is
  written to `.dck` and used for the human seat instead of a random precon.
  AI still gets a random precon (or a chosen one later).

## The table
- [x] **T5 — Visual board.** Render `board.state`: both players' life, hand
  (card images), battlefield (tapped state), the stack, active/priority
  markers. Decisions surface as clickable cards where they map to a board
  object, buttons otherwise. Card images from the card service.
- [x] **T6 — Seating / loading UX.** Replace the silent ~22s wait with a clear
  "setting up your game…" state driven by the engine.message events.

## Deferred to later (explicitly not this session)
- Animations/motion polish, undo (needs bridge patch), 3–4 player pods,
  auto-bracketing, AI deck registry/gameplans, accounts/auth, the warm-pool
  startup optimization (#3).
