# Precons: every published Commander deck in the registry, each one 100 cards with the right commander

Owner ask (2026-09-17, after the Chaos Incarnate reports): "look if there are
any other missing precons. i want them fully supported." Audit of
`server/data/precons/` (98 files, from mage-bench) against MTGJSON's deck
list (`https://mtgjson.com/api/v5/DeckList.json`, type `Commander Deck`,
190 entries; decklists are facts, free data under plan §07) and the local
`xmage-cards.txt` / `cards.sqlite3` of 2026-09-15 (same 32 283 engine rows
as fullpod-dev's pin). Audit scripts, if wanted again: they are ~40 lines of
Python over `DeckList.json` + `decks/<fileName>.json`.

## What is wrong today

- **69 published precons are missing** (Collector's/Display editions,
  Secret Lair drops and the 2009 MTGO theme decks not counted). By set:
  C20 Enhanced Evolution; NCC Riveteers Rampage; all four CLB; DMC Painbow;
  all four 40K; all four SCD; all five MOC; all four LTC; all four WHO;
  LCC Ahoy Mateys; all four MKC; all four PIP; all four M3C; BLC Family
  Matters; DSC Death Toll, Miracle Worker; both DRC; all five TDC; all four
  FIC; both EOC; both ECC; TMC Turtle Power!; all five SOC; all four MSC.
  **52 of the 69 are engine-clean today**; 17 are not (below).
- **11 bundled lists are short or wrong.** The mage-bench source dropped
  adventure / transform / split cards and any name with a diacritic, and
  in two cases the drop took the face commander with it:
  Animated Army 99 (Brightcap Badger), Blood Rites **97** (Clavileño — the
  face commander — Bartolomé del Presidio, Promise of Aclazotz; the
  registry says Carmen), Desert Bloom 99 (Heaven // Earth), Endless
  Punishment 98 (Spiked Corridor, Séance Board), Explorers of the Deep 99
  (Commit // Memory), Fae Dominion **96** (four adventure cards; and
  `KNOWN_COMMANDERS` names Alela — the face commander is Tegwyll, Duke of
  Splendor), Legends Legacy 99 (Wear // Tear), Peace Offering 99
  (Realm-Cloaked Giant), Virtue and Valor 99 (five cards differ), Jump
  Scare 98 (**14 cards missing, 12 that aren't in the precon** — not the
  published list), Vampiric Bloodlust and Call the Spirits (one or two
  swapped cards).
- **Veloci-Ramp-Tor is broken**: 102 cards, Ghalta and Regal Imperiosaur
  extra, and its two `SB:` lines are *Dinosaur Egg* and *Regal Behemoth*,
  so `_sb_commander` seats **Dinosaur Egg** as the commander
  (`precons.py:96`); Pantlaza, Sun-Favored sits in the mainboard.
- **Two lists carry ASCII'd names the index doesn't know**: Eternal
  Bargain "Lim-Dul's Vault", Political Puppets "Jotun Grunt". Played as a
  precon they load (the engine resolves `[SET:NUM]`), but a *clone*
  (`POST /api/decks {precon_id}`) yields a deck `validate()` marks
  `unresolved`, which `POST /api/games` refuses (422). See
  `todo/accented-card-names-refused.md` for the index side.
- **Seven files aren't precons**: `geoffs-daxos-of-meletis`, `tasigur`,
  `tasigur-bgu`, `zurgo`, `zurgo-helmsmasher-rwb` (mage-bench test decks,
  the pairs identical) and `lorehold` / `prismari` (duplicates of Lorehold
  Legacies / Prismari Performance). Nothing references them.
- **Partners show as one commander**: Heads I Win, Tails You Lose lists
  Okaun only (`_sb_commander` returns the first `SB:` line); the `.dck`
  carries both, the lobby doesn't.
- `commander_inferred` / `KNOWN_COMMANDERS` (22 hand entries, one of them
  wrong) exist only because the source lacked an `SB:` line.

## The change

1. **A sync CLI, not hand edits**: `python -m fullpod_server.precon_sync`
   (local authoring tool, same standing as `deck_gen` —
   `todo/golden-decks-authoring-pipeline.md`) reads MTGJSON's list and
   each `decks/<fileName>.json`, and writes `server/data/precons/<slug>.json`
   in the shape the store already reads: `{name, set, released, source,
   strategy, cards}` with every commander on an `SB:` line and cards as
   `N [SET:NUM] Name` using MTGJSON's `setCode`/`number` (the precon's own
   printing, so "chosen printings" on a clone match the box). Names are
   the oracle names (diacritics kept — `Lim-Dûl's Vault`); split cards
   `A // B`; adventure/transform cards by front face, as the existing
   files already do. Skip Collector's/Display editions, TD0, SLD. Idempotent:
   re-running after a pin bump only adds what the engine newly covers.
   `strategy` is kept from the existing file where there is one and
   hand-written for the new 52 (one line each; not a model call).
2. **Only engine-clean decks land.** The sync validates every card
   against `implemented_cards()` (with the diacritic fix) and the index,
   and refuses to write a list that isn't 100 cards, commander resolved,
   all cards known and implemented; it prints the skipped ones. Today that
   is 17: the five **MOC** (Ichor Elixir), **MKC** Blame Game (3) and
   Revenant Recon (Eye of Duskmantle), **M3C** Tricky Terrain (Desert
   Warfare), **BLC** Family Matters, **DSC** Death Toll and Miracle Worker,
   **ECC** Dance of the Elements (each: the commander itself), **TMC**
   Turtle Power! (2), and the four **MSC** Marvel decks (11–18 each). They
   arrive on their own when a later engine pin implements the cards.
   Candidates for `todo/upstream-prs-magefree.md`: Ichor Elixir alone
   unlocks five decks; four commanders unlock four more.
3. **Regenerate the 91 matched lists** from the same source (fixes the 11
   short ones, Veloci-Ramp-Tor, Jump Scare, the two ASCII names, Blood
   Rites and Fae Dominion's commanders); delete the seven non-precons;
   delete `KNOWN_COMMANDERS`, `infer_commander` and `commander_inferred`
   (every file now has `SB:` lines; the lobby stops needing the inference
   and `derived-data-open.md`'s note about the table goes with it). Keep
   the `precon_id` slugs for the 91 so existing table/game specs and
   goldens still resolve.
4. **Partners**: `PreconStore` returns `commanders: list[str]`; the lobby
   shows both names; `seat name after its commander` uses the first.
5. **A test asserts the invariants over the whole directory**: 100 cards,
   ≥1 `SB:` line, every name in the index, every name implemented
   (`xmage-cards.txt` is seeded in the test image, `preprocess.py`
   `SEEDED`). `docs/decks.md` "All 98 precons are clean" becomes that test.
6. Lobby: ~143 precons is fine behind the existing filter box
   (`Lobby.tsx:413`); sort newest release first and show the set code and
   year on the card so the five-per-year sets read as groups. "Random
   precon" picks from the whole registry.

Not in scope: decks whose cards the engine lacks (they're the sync's
skip list, not a to-do here), Secret Lair Commander decks, gameplans for
precons (the registry's `strategy` line is what the pilot gets today).
