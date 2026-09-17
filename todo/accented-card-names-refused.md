# Card names with diacritics are refused: the engine list is ASCII, the index is not

Found auditing the precons (`todo/precon-registry-complete.md`), but it
hits every user deck.

- XMage names cards without diacritics: `xmage-cards.txt` has `Lorien
  Revealed`, `Eowyn, Shieldmaiden`, `Kharn the Betrayer`, `Seance Board`,
  `Clavileno, First of the Blessed`. Scryfall (the index) keeps them:
  `Lórien Revealed`, `Éowyn, Shieldmaiden`, … `xmage_cards.is_implemented`
  is an exact set lookup (`xmage_cards.py:76`), so `validate()` marks
  every such card `unsupported` ("Not in the game engine yet") and
  `POST /api/games` refuses the deck with 422 — for a card the engine
  has. Lórien Revealed is in a large share of blue Commander decks. The
  LTC precons alone carry 4–5 such names each.
- The other direction: `CardIndex.get` is `name = ? COLLATE NOCASE`
  (`card_data.py:289`) with no fold, so a pasted `Lim-Dul's Vault` or
  `Jotun Grunt` (how most sites and the old precon files spell them) is
  `unresolved`, also a 422. Verified on fullpod-dev 2026-09-17:
  `/api/cards/by-name/Lim-Dul's%20Vault` → "card not found",
  `Lim-Dûl's Vault` → found.

Fix both at the seam, one fold function (`unicodedata.normalize("NFKD")`
minus combining marks) in `card_data.py`: `is_implemented` folds both
sides (fold the cache once at load, not per lookup); `CardIndex.get`
falls back to a lookup on a folded-name column (add `name_ascii` to the
`cards` and `faces` tables in the index build — bump the schema version
so `make data` rebuilds; the alias table the same way). `to_dck` keeps
writing the index's name: the engine resolves `[SET:NUM]` first and its
own name fallback is ASCII, so writing the folded name there is the
safer choice — check `Mage.Player.Seat`'s importer before deciding.

Tests: `Lórien Revealed` implemented; `Lim-Dul's Vault` resolves to
`Lim-Dûl's Vault`; a deck with both passes `validate()` and renders a
`.dck` the engine loads (seat harness, one golden or the existing deck
load test).
