# Decks and the deckbuilder — design (as built, 2026-09-15)

Covers the card index, deck import/validation, the bracket estimator, the
deckbuilder UI, printings, and engine-compatibility checks. Server code:
`card_data.py`, `decks.py`, `brackets.py`, `printings.py`, `xmage_cards.py`;
client: `Deckbuilder.tsx`.

## Card index

`card_data.py` reads the Scryfall oracle bulk (`~/workspace/mtg/
oracle-cards.jsonl` on the dev box; built into the image in prod) into a
SQLite + FTS index (`cards.sqlite3`, sub-second build, sub-ms search).
Stored per card: oracle text, mana cost, type line, colour identity,
legalities, set/collector number (for `.dck` export), `image_uris`
(hotlinked at runtime — never bundled), `game_changer`, `edhrec_rank`,
`keywords`. Face names (`card_faces[].name`) are indexed as aliases
(schema v3): a back face or split half resolves to its card with that
face's text, cost and image (`full_name` + `face` in the response), so
`/api/cards/by-name/Murkwater Pathway` returns the back-face art.

**Flavor names** (schema v4): a Universes Beyond printing can print a card
under another name — "Widow-Making Infiltrator" is Dauthi Voidwalker in
Marvel Universe (MAR 63). Scryfall keeps `flavor_name` at the *printing*
level, so it exists in the default-cards bulk and never in oracle-cards,
which is what this index is built from; decklist sites export the flavor
name, so a pasted list can carry names no oracle row has. ~550 of them are
**generated, never committed** (`python -m fullpod_server.preprocess
flavor-names`, from the Scryfall API or a local default-cards dump with
`--bulk`): the file is a compilation of other companies' trademarks, and it
goes stale with every crossover set. 544 of the 554 resolve against the
current oracle file, and none collide with a real card or face name. With no
alias file the index simply has no aliases — flavor names then report as
unknown names, which is the pre-existing behaviour. `get()` resolves a flavor name to its real card, keeps
that printing's set/collector number (so the pasted art is what shows) and
returns `flavor_name` alongside. Real names always win the lookup.

Endpoints: `GET /api/cards/search`, `GET /api/cards/by-name/{name}`,
`GET /api/cards/{oracle_id}/printings`.

## Import, validation, export

`decks.py` parses pasted lists (Arena, MTGO, plain `<count> <name>`, and
the Moxfield `.txt` layout: mainboard, blank line, commander). Moxfield's
`(SET) NUM` and `*F*` suffixes are kept as the chosen printing.
`validate()` checks 100 cards, commander colour identity, unresolved names,
engine-unsupported cards (below) and returns the bracket estimate. A deck
with no commander is flagged and refused (`commander_error`): every game
is Commander, and a commanderless deck used to seat a player with an empty
command zone, the commander buried in the library (reports `f99f3bc05f`
and `d85d02cf79`). `POST /api/games` and a pod table's seat both stop with
"this deck has no commander". Import
and save run `canonicalize()` first: flavor names become the names XMage
knows, adopting that printing when the line didn't choose one. Everything
downstream of the index — the engine-implemented check, the `.dck` writer
— uses the resolved `card["name"]`, never what the user typed, so a deck
saved before the alias file existed still exports correctly. Decks
persist per account through `DeckStore`; export is XMage `.dck` in the
`1 [SET:NUM] Name` form the engine parser requires (the engine's deck
importer falls back to name resolution when it lacks that printing).

`POST /api/decks/parse` parses without saving — used by the bulk text
editor so unknown names are flagged rather than dropped.

**Precons are playable and clonable.** `GET /api/precons` lists the
bundled decks (`server/data/precons/*.json`); a seat can play one as-is,
and `POST /api/decks {precon_id, name?}` clones one into your decks
(commander and printings kept) so it can be adapted. The lobby's precons
list has a "Clone" button that clones and opens the deckbuilder.

## Bracket estimate

`brackets.py` estimates the Commander bracket from: Game Changers (the
Scryfall `game_changer` flag), curated mass-land-denial and extra-turn
lists, and tutor detection. Shown in the deckbuilder header ("bracket 3
(Upgraded) · 2 GC", hover for reasons) and on the lobby deck cards.

Not detected: two-card infinite combos — that needs Commander Spellbook
data. The estimate is computed on save/load; if the rules change, bump a
version so stored estimates recompute.

## Deckbuilder UI

- **Card view** (default): the deck grouped by type as card images with a
  count badge and a chosen-set badge; tap a card for a sheet with −/+, the
  art picker, remove, make commander, and oracle text. **List** keeps the
  compact lines. The choice is remembered per browser.
- **Mana curve**: histogram of nonland cards by mana value (0–7+) with the
  average, at the top of the list; client-side from `cardInfo`.
- **✎ Edit as text** (Moxfield-style bulk edit): the whole list as
  `1 Name (SET) NUM` lines + blank line + commander. Apply parses via
  `POST /api/decks/parse`, keeps the chosen art for lines that didn't
  re-specify a printing, and flags unknown names.
- **Printings**: an "art" badge per line opens a grid of thumbnails
  (`printings.py` fetches `unique=prints` from Scryfall lazily, paginated,
  cached 7 days on disk); "Default art" clears. `DeckCard` carries optional
  `set_code` / `collector_number` / `image` / `image_small`. In play your
  cards use your chosen art (`useCardReader` reads the seat deck's images).
  The board's image lookup takes the card's owner — the controller's name,
  or the board's `owner` field for a stolen permanent — and the chosen
  printing applies only to your own cards: an opponent's copy of a card
  you run shows the default art (2026-09-17). Limits: tokens/copies have
  no printing; an opponent's deck's chosen printings are not shown (the
  client only reads your deck).
- **Unsupported cards** are badged "⚠ no engine" in both views.

## Engine-supported cards

`xmage_cards.py` derives the implemented-card list from the engine's
`SetCardInfo(...)` lines, then subtracts XMage's hidden mutate list
(`ExpansionSet.HIDE_MUTATE_CARDS` / `MUTATE_CARD_NAMES`) — those cards are
in the set files but dropped before the card DB is built, so the engine
answers "Card not found" for them (cache v3; names with escaped quotes
such as `Kongming, "Sleeping Dragon"` are handled). `validate()` reports
`unsupported`; `POST /api/games` refuses a deck containing one (422 "The
game engine doesn't have … Swap them out") instead of hanging at
"Seating players…". It refuses `unresolved` names the same way (422, with
the names) — those used to render as the placeholder printing `[PLST:1]`,
which the engine rejects mid-launch. As a second line of defence a "Card
not found" from the engine fails the game at creation with the card
named. Both lists are badged per card in the deckbuilder ("⚠ no engine",
"⚠ unknown card") and reported in `warnings`.

Why this matters: the original symptom was a deck hanging for 240 s at
seating with no hint; the engine's H2 DB has 88 288 cards / 30 917 names,
so nearly everything is playable, but the few gaps must be visible before
a game starts. All 98 precons are clean.
