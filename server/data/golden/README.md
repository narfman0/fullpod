# Golden decks — the curated AI opponents

One `<slug>.json` per deck, committed like the precons next door. A deck is
the list **and** the gameplan a person read against that exact list:

```json
{
  "name": "Graveyard Grinders",
  "bracket": 3,
  "archetype": "aristocrats",
  "notes": "Grindy, interaction-light, wins late off recursion.",
  "provenance": "EDHREC average list, 2026-09-19, trimmed by hand",
  "cards": ["1 [LCC:300] Sol Ring", "…", "SB: 1 [C20:2] Meren of Clan Nel Toth"],
  "gameplan": "## Deck identity\n…",
  "gameplan_hash": "<the decklist's hash>"
}
```

Candidates are written by `uv run python -m fullpod_server.deck_gen`, reviewed
by hand, and committed; `deck_gen --check` re-validates what is here against
the card data and the engine. How and why: `docs/golden-decks.md`.
