# Decks and the deckbuilder — design (as built, 2026-09-15)

Covers the card index, deck import/validation, the Moxfield link, the bracket
estimator, the deckbuilder UI, printings, and engine-compatibility checks.
Server code: `card_data.py`, `decks.py`, `moxfield.py`, `brackets.py`,
`xmage_cards.py`; client: `Deckbuilder.tsx`, `Lobby.tsx`.

## Card index

`card_data.py` reads Scryfall's `default_cards` bulk (every printing;
`~/.fullpod/default-cards.jsonl` from `make data` on a dev box, the data
image in prod — `docs/derived-data.md`) into a SQLite + FTS index
(`cards.sqlite3`, a few seconds to build, sub-ms search). Stored per card:
oracle text, mana cost, type line, colour identity, legalities, the default
printing's set/collector number (for `.dck` export) and `image_uris`
(hotlinked at runtime — never bundled), `game_changer`, `edhrec_rank`,
`keywords`, and since schema v6 (2026-11-27, #98) `power`, `toughness` and
`loyalty` as the strings Scryfall prints (`*`, `1+*`, `X`; `""` for none;
on a card of several faces the row's are its first face's and each face has
its own); and, since schema v5 (2026-09-18), every English paper/MTGO
printing of the card in a `printings` table, ordered by one rule
(`printing_order`: plain printings first, newest first) whose first entry is
the card's default art. Face names (`card_faces[].name`) are indexed as aliases
(schema v3): a back face or split half resolves to its card with that
face's text, cost and image (`full_name` + `face` in the response), so
`/api/cards/by-name/Murkwater Pathway` returns the back-face art.
`CardIndex.whole(name)` is `get` plus a `faces` list of every face of such a
card, for a reader that needs all of it (a gameplan's author,
`ai-opponents.md` "Gameplans").

**Flavor names** (schema v4): a Universes Beyond printing can print a card
under another name — "Widow-Making Infiltrator" is Dauthi Voidwalker in
Marvel Universe (MAR 63). Scryfall keeps `flavor_name` at the *printing*
level; decklist sites export the flavor name, so a pasted list can carry
names no card row has. ~530 of them (English printings; `docs/derived-data.md`)
are **generated, never committed** (`python -m fullpod_server.preprocess
flavor-names`, out of the same bulk): the file is a compilation of other
companies' trademarks, and it goes stale with every crossover set. None
collide with a real card or face name — every card name in the bulk is
checked, not just the flavor-named printings'. With no
alias file the index simply has no aliases — flavor names then report as
unknown names, which is the pre-existing behaviour. `get()` resolves a flavor name to its real card, keeps
that printing's set/collector number (so the pasted art is what shows) and
returns `flavor_name` alongside. Real names always win the lookup.

Endpoints: `GET /api/cards/search`, `GET /api/cards/by-name/{name}`,
`GET /api/cards/{oracle_id}/printings`.

## Import, validation, export

A deck is a document of the account's in the store; an account holds at
most `MAX_DECKS_PER_ACCOUNT` (500, `routes/decks.py`, #130) and a new one
past it is `409` (delete one first). Saving a deck it already holds is
never refused, and the owner is not capped.

`decks.py` parses pasted lists (Arena, MTGO, plain `<count> <name>`, and
the Moxfield `.txt` layout: mainboard, blank line, commander). A list that
marks no commander — no blank line, no `SB:`, no `Commander` header —
follows Moxfield's own import rule (owner decision, 2026-10-14): the
final entry, when it is one copy of a card that could be a commander
(`can_command`: a legendary creature by its front face, or text that says
"can be your commander"), is the commander, moved out of the mainboard
with its printing and tags (`adopt_trailing_commander`). The rule reads
the card index, so it runs where the routes parse (`POST /api/decks
{paste}`, `/decks/parse`, `deck_gen`'s file import) and not in the
index-less file imports; a list ending on a land, a four-of or an unknown
name stays commanderless and is refused as before. Moxfield's
`(SET) NUM` and `*F*` suffixes are kept as the chosen printing; trailing
`#tag`s are the line's tags (below). A `Considering` or `Maybeboard`
header, with or without a `#`, starts the considering board (below);
`Sideboard` and any other `#` header (`# Proxies`) are still skipped.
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
editor so unknown names are flagged rather than dropped. It answers with
the considering board too, and an unknown name on it is reported like any
other.

**Naming an import** (2026-09-20). `POST /api/decks {paste}` with no
`name` names the deck after `commanders[0]` — a deck is its commander's,
the way players say it — and falls back to `"Imported deck"` only when the
list has no commander. The lobby's paste box therefore leaves its name
field blank, with the placeholder "Deck name (your commander's, if left
blank)"; it used to pre-fill "Pasted deck", a second default for the same
thing, so every unnamed import landed under a name nobody chose. A typed
name still wins. Known limit: two imports of one commander get one name —
they are separate decks with separate ids, and the editor renames.

### Considering (2026-09-20)

Moxfield's maybeboard, called **Considering** here: cards you are
thinking about that are not in the deck. `Deck.considering` is a list of
`DeckCard`s like the mainboard (a chosen printing, tags), stored and sent
in the same shape (`POST /api/decks {considering}`; a record from before
the board existed reads as empty), and it is **not part of the 100**:
`card_count`, `validate` (a typo on it never fails the deck), the `.dck`
export, the game's seat deck, the bracket estimate and the strengthen
read all ignore it. `canonicalize` and the printing-art fill do cover it,
so it shows with the same names and art as the deck. The text editor
writes it as a `Considering` section after the commander, and the parser
reads that (or Moxfield's `Maybeboard`) back, so a Moxfield `.txt` export
brings its maybeboard in as Considering.

### Tags (2026-09-20)

Moxfield-style tags on a line — "ramp", "wincon", "cut?" — are the
player's own notes: free text, several per card, `DeckCard.tags`,
absent from the record and the wire when empty (`clean_tags`: trimmed, a
leading `#` dropped, no blanks, no repeats, order kept). The text editor
writes them the way Moxfield does, as `#tag` suffixes after the printing
(`1 Sol Ring (CMM) 123 #ramp #cut?`), and the parser reads them back, so
a re-pasted list keeps its tags. A line takes up to ten, 40 characters each
(`models.DeckCardIn`, `api.md` conventions). Nothing else reads them: not the engine,
the pilot, the gameplan or Strengthen.

## The Moxfield link

**There is no Moxfield sync** (owner decision, 2026-09-29: "too flaky,
remove moxfield sync. just hyperlink from the edit deck menu... there should
be no scraping or direct moxfield interaction or web requests"). Nothing in
this repo reaches `moxfield.com` — not the box, not the browser, not the
operator's CLI. What is left is a link a deck can carry, and a list that
arrives the way every other list arrives: as text you paste.

### Why it went

There was a sync, built 2026-09-19: `POST /api/decks/{id}/moxfield/sync`
fetched `api2.moxfield.com/v3/decks/all/{public_id}`, rendered their boards
as the paste layout, and saved it over the same `deck_id` with a diff of
what moved. It worked from a laptop and never worked from a box:

```
POST /api/decks/e1f57320606a/moxfield/sync  (fullpod-dev)
  -> 502 "Moxfield turned the request away (403) — the deck is unchanged"
moxfield.fetch_deck("mdyk7Zw6tEuRmAR86ijzPw")  (the owner's machine)
  -> 200, 82 lines with their printings
```

Same deck, same public id, same `User-Agent`, both within a minute
(2026-09-28). Cloudflare turns Fly's egress away and answers a home
connection. Their API is not public and there is nothing to ask for, so the
choices were a proxy egress, an operator-only feature, or removal. The
feature was a button that could not work anywhere the app is deployed, on
every linked deck and on "Sync all" — eleven of the owner's decks on
`fullpod-dev` showed it — and the honest version of it is a hyperlink.

### What a link is now

- **`Deck.source = {"moxfield": public_id}`**, set through
  `POST /api/decks/{id}/moxfield {url}` (a link or a bare id;
  `moxfield.public_id`), cleared by an empty `url`. The route stores a string
  and makes no request; `tests/test_moxfield.py::test_linking_fetches_nothing`
  fails the build if it ever does.
- **The deck's own page links out to it** — `Moxfield ↗` in the
  deckbuilder's action row, next to Link / Unlink, which is where the owner
  asked for it. The lobby row shows the link on the deck card's meta line.
- **The link survives editing.** A `POST /api/decks` naming an existing
  `deck_id` replaces the whole document, so the route carries the stored
  deck's `source` (and its token art) forward — otherwise a save from the
  builder would quietly unlink the deck.
- **`moxfield.py` is two string functions**: `public_id` and `deck_url`. No
  `httpx`, no rate limit, no error type, no diff.

### Getting a list in or out

Export it there, paste it here — the route Moxfield's own `.txt` export was
already shaped for ("Import, validation, export" above keeps their
`(SET) NUM` printings, `#tag` suffixes and `Maybeboard` section). A player
does it in the lobby's paste box; the owner can do it across a box with
`client.py decks add` (below).

**A pasted link is refused, not fetched and not parsed.** `public_id` says
yes to a bare id and to any `moxfield.com/decks/…` URL, and such a paste
would otherwise import as one unknown card, so the route answers 400 with
`routes/decks.LINK_IS_NOT_A_LIST` and the lobby says the same thing with the
box still open and the text still in it: *"That's a link, not a decklist.
Open the deck on Moxfield, Export → .txt, and paste the list itself — then
add the link on the deck's own page to keep a way back to it."* The guard is
`public_id`'s "no newline" rule, so a real list is never mistaken for a link.

Also not in scope, and never was: writing back to Moxfield, and importing an
account's collection — both need their auth.

### The shelf as a CLI (2026-09-28)

Server maintenance is CLI tools (AGENTS.md), and keeping the owner's decks
current on a box is the second thing done more than once here.
`python -m fullpod_server.client --base <box> decks …`, one line per deck,
every template in `client.py` and tested in `tests/test_client_decks.py`.
Nothing here reaches Moxfield either — the sync verb went with the feature
(2026-09-29), and `add` reads a file instead:

- `list [--json]` — every deck: `id  name  commander  cards  art  plan
  moxfield-link`, with the validation warnings indented under a deck that has
  any. `art` is how many lines carry a chosen printing: a deck imported from
  a printing-less paste reads with default art, and that is invisible in the
  lobby until you open it.
- `add FILE [--name …] [--deck-id …]` — a decklist file as a deck on the
  box, read on this side and posted through the ordinary import route, so it
  gets the same canonicalize / printing-art / validate pass any import gets.
  With `--deck-id` it replaces that deck's list instead of adding a deck: the
  deck keeps its id, its name (unless `--name` says otherwise) and its link,
  and only the cards move. That is the old `sync`, with "export it yourself"
  where the fetch used to be — which is also the whole workflow for a shelf
  on a box: export each deck, `add --deck-id` each file.
- `link DECK_ID [URL]` — set the Moxfield deck a list is maintained on, for
  the deck's page to link out to; no URL unlinks.
- `rm DECK_ID` — delete a deck from the box.

**Precons are playable, readable and clonable.** `GET /api/precons` lists
the bundled decks (`server/data/precons/*.json`, newest release first); a
seat can play one as-is; `GET /api/precons/{id}` returns one in the deck
shape — mainboard and commanders as `DeckCard`s, validation, and the
`strategy` line off the box — for the read-only view ("Opening a deck
read-only"), with the `precon_id` as its `deck_id` and nothing stored; and
`POST /api/decks {precon_id, name?}` clones one into your decks (commander
and printings kept) so it can be adapted. The GET and the clone share one
parse (`routes/decks.precon_deck`), so what you look at is what you get.
The registry itself: "Precons" below.

## Names without diacritics

XMage spells every card without diacritics (`Lorien Revealed`, `Eowyn,
Shieldmaiden`, `Lim-Dul's Vault`), and so do most decklist exports;
Scryfall — the index — keeps the marks. The two meet on the folded form
(`card_data.fold_name`): `CardIndex.get` falls back to a folded lookup
(a table of the few hundred names that fold to something else, built
once), `xmage_cards.is_implemented` folds both sides, and `to_dck`
writes the folded name — the engine's importer drops a printing whose
name isn't its own and then looks the card up by the name given, so an
accented name in a `.dck` failed twice. Before this (2026-09-17) a deck
with `Lórien Revealed` was refused as "not in the game engine" and a
pasted `Lim-Dul's Vault` as unknown. Board events carry the engine's
spelling, which is why the fallback lives in `get` and not in the parser.

## Precons

Each precon has a reviewed gameplan beside it in
`server/data/precon-gameplans` (`ai-opponents.md` "Gameplans").

The registry is every published Commander precon whose cards the engine
has: 165 of MTGJSON's 178 (2026-12-30, engine pin `cfe6d70`, XMage
1.4.64 — which added Tricky Terrain; 1.4.63 on 2026-11-27 had added
Blame Game, Revenant Recon, Multiverse Reforged and
Wakanda Forever, #96; 1.4.62 on 2026-10-05 had added the five March of
the Machine Commander decks, the five Foundations Commander decks, five
SOC decks, Turtle Power! and Hatsune Miku). `python -m
fullpod_server.precon_sync` (`make precons`) is the only way a file gets
there — a local authoring CLI in the same standing as `deck_gen`, which
writes the golden decks beside them (`golden-decks.md`): it reads MTGJSON's
`DeckList.json` (type "Commander Deck"; Collector's/Display editions,
the two Commander Anthologies and MTGO's 2009 theme decks skipped —
they repeat other lists) and each deck file, cached under
`FULLPOD_MTGJSON_CACHE`, and writes `<slug>.json` as `{name, set,
released, source, strategy, cards}`: the cards as `N [SET:NUM] Name` in
the precon's own printings, every commander on an `SB:` line — MTGJSON's
own `commander` entry, so the one a table seats is the face commander on
the box (partners are two lines; the lobby shows both) — names spelled the
engine's way (folded; split cards `A // B`, other multi-face cards by
their front face). A list lands only when it is 100 cards, has a commander, and
every card is in the index and implemented by the engine; the rest are
printed as held back and arrive on their own once a later engine pin
covers their cards (today, 13: the four Doctor Who decks on shelved or
unfinished cards; Exit from Exile and Odds and Ends, one and two cards;
three Marvel decks, four to ten cards each; and the four Star Trek
decks, five to 24 cards each). Pin
`6273b0a` (2026-09-19) unlocked the four decks whose commander was the
only gap — Family Matters, Death Toll, Miracle Worker and Dance of the
Elements (`engine-fork.md` "What could go upstream").
The gate is proven against the engine itself (last run 2026-09-19, pin
`6273b0a`): every committed `.dck` through `DckDeckImporter` on a built
fork, 100 cards and no "can't find card" — which is how the ten
shelved/unfinished decks were found, and the derivation fixed
("Engine-supported cards").
The face commander matters most in the three sets that print a second new
legend per deck and leave it in the mainboard — DSC, WOC and CMM — where
the hand fallback this replaced took the lower collector number and so
seated the backup (Kianne DSC:2 over Zimone DSC:8): `tests/test_precons.py`
pins the face commander of all ten published decks of those sets, so a
re-sync can't quietly swap one.
`--check` re-validates the committed files against the local index and
engine list: run it on an engine pin bump, then the sync to pick up what
the pin unlocked. Re-runs keep a file's slug (found by name — game
specs, table seats and goldens name precons by it) and its `strategy`,
the one-line plan the pilot and the lobby show, written once when the
deck arrives (the 17 that 1.4.62 added, the four that 1.4.63 added and
the one that 1.4.64 added
were written from each deck's reviewed gameplan).
**Precons are as printed** (owner decision, 2026-09-17): the sync doesn't
errata them, so three carry what the box did — Mystic Intellect's
Dockside Extortionist and Political Puppets' Trade Secrets (banned since
they were printed) and Upgrades Unleashed's second Mossfire Valley
(WotC's own list). A game plays them; a clone shows `validate()`'s
warning. `tests/test_precons.py` asserts the structural half over the whole
directory (100 cards, an `SB:` line, folded names, provenance, a
strategy) on every run; the card-by-card half needs the real data and is
the sync's.

History: the first 98 files came from mage-bench, whose source had
dropped adventure, transform and split cards and every accented name —
eleven lists were 96–99 cards, two of them without their face commander
(Blood Rites, Fae Dominion), Veloci-Ramp-Tor seated *Dinosaur Egg* as
its commander from a stray `SB:` line, Jump Scare wasn't the published
list, and seven files weren't precons at all. A hand table of 22 face
commanders (`KNOWN_COMMANDERS`) and a collector-number inference covered
the missing `SB:` lines; both are gone.

## Bracket estimate

`brackets.py` estimates the Commander bracket from: Game Changers (the
Scryfall `game_changer` flag), curated mass-land-denial and extra-turn
lists, and tutor detection. Shown in the deckbuilder's summary strip
("bracket 3 (Upgraded) · 2 GC", hover for reasons) and on the lobby deck cards.

Not detected: two-card infinite combos — that needs Commander Spellbook
data.

Every estimate carries the version of the rules that made it
(`brackets.RULES_VERSION`). Your own decks are estimated on save/load, so
they read by today's rules either way; a generated opponent's estimate is
written once into its registry record and shown ever after (the lobby row),
which is why reading such a deck (`AIDeckStore.get`/`list`) re-estimates it
and writes the new reading back whenever the stored version is older than
the rules'. Bump the constant when a list, a threshold or a signal changes
and the registry catches up on its own, one write per deck, instead of
waiting for someone to notice. A lookup that resolves none of the deck's
cards is a box with no card index rather than a deck of unknown cards: the
stored estimate stands.

## Deckbuilder UI

One panel (since 2026-09-20; before that a search column beside the list,
and two tabs on a phone). The Decks tab's row is Play, Edit and — for a
linked deck, its Moxfield link on the card's meta line; everything you *do*
to one deck (Strengthen, Link / Unlink, Delete) is in the editor with it,
because the shelf had grown busy.

- **Header and summary strip** (since 2026-10-14): the header is only ← Decks,
  the name and the buttons (Save, Save & Play; Clone and Play on a deck
  that isn't yours). Under it one strip says what the deck is: the
  commander's art as a small tile with the ★ badge (tap opens its sheet —
  art, tags, Remove as commander — as any tile does), its name, the
  identity pips, the count · bracket · GC line, the compact mana curve and
  the warning, plus a view's strategy note or an import's flash. One row
  on a desktop, two tight rows on a phone. The strip's tile is the
  commander's only one: there is no separate Commander group in either
  view. With no commander it says "No commander — tap ★ on a legendary
  creature" in muted text. Before this, on a 390px phone the name, three
  wrapped lines of meta, the pips, the buttons, the search, the tabs, two
  rows of toolbar links, the curve and a full-width band holding one
  commander tile all came before the first card; now the first card
  starts about a third of the way down. On a phone the header is one row: the name field gives way and
  the three buttons never wrap their words ("Save & Play" first drew on
  three lines and "← Decks" on two, with the name field beside them).

- **Toolbar on a phone**: Edit as text, Strengthen, the Moxfield links,
  Duplicate and Delete deck fold into one ⋯ button (under 760px wide);
  it opens a small vertical list that any pick, a click outside or Esc
  closes. On a desktop they stay the row they were. The Cards / List /
  Gameplan tabs stay visible everywhere.
- **Search**: a small field at the top of the list. Typing pops a box of the
  top few hits under it — art, name, cost, type line; ↑/↓ and ↵ or a click
  adds the hit to the deck and clears the field for the next one, a ★ on a
  legendary creature makes it the commander, Esc or a click elsewhere
  closes the box. Making a card the commander moves its line out of the
  mainboard (one copy; chosen art and tags come along) and returns the
  commander it replaces to the deck; "Remove as commander" puts the card
  back among the 99. Until 2026-10-14 promotion copied the line, so the
  deck read 101 with the commander twice and failed validation. The exact-name-first rule for deck lines (`infoByDeckName`,
  never search — "Sol Ring" vs "Ring Out") is unchanged.
  A hit already in the deck carries a muted badge — "in deck", "commander"
  or "considering" — because in a singleton format that is the fact you
  want before adding (picking it still adds one more to the mainboard). A
  hit whose colour identity isn't inside the commanders' is dimmed with
  "outside the commander's colors" on hover, still pickable; until every
  commander's card info has loaded nothing is dimmed, so a guess never
  hides a legal card. The field and the view/toolbar row stick to the top
  of the scrolling list, so adding a land after scrolling to the bottom is
  no scroll back up; on a phone only the field sticks, since the wrapped
  toolbar would take too much of the screen. There the toolbar stays
  `position: relative` (the ⋯ menu's anchor) with its sticky `top`
  offsets set back to `auto` — when the ⋯ menu first made it relative
  they applied, and drew the row 44px below its slot, over the tag filter.
- **Card view** (default): the deck grouped by type as card images with a
  count badge, a chosen-set badge and the line's tags; tap a card for a
  sheet with −/+, the art picker, tags, ⇄ Considering, remove, make
  commander, and oracle text. **List** keeps the compact lines, tags as
  chips. The choice is remembered per browser. A tile is about 105px wide —
  enough to know the art, not to read the card — so on a desktop (a device
  that hovers, wider than 760px) resting the mouse on one (the summary
  strip's commander tile too) for 350 ms shows the card's large image,
  300px wide, beside the tile and inside the viewport. It is one preview for the whole editor, placed from the tile's
  rect rather than following the pointer; it goes on mouseleave, a click
  (which still opens the sheet) or a scroll, and a touch screen never gets
  it. The read-only view has it too: it is reading, not editing. It also
  goes, pending or shown, whenever card info arrives or the sort changes:
  the groups re-order then, so the tile under a resting pointer can
  change with no mouse event, and the preview showed the card that used
  to be there (seen on first open, 2026-10-14).
- **List view, built for a singleton deck** (2026-10-14): a −/+ on all 99
  lines was mostly noise, so the pair shows only on a line of more than one
  copy or a basic land (`type_line` starts with "Basic"; no card info counts
  as nonbasic). Every other line is `quiet`: its −/+ keep their place but
  show on hover or keyboard focus only (opacity, not removal — Tab still
  reaches them; on a phone the first tap reveals them). The printing badge
  sits right after the name and tag chips rather than at the far end of a
  wide row, and ends it (the commander has no line: its tile is the
  summary strip's). From 1000px the
  type groups flow into columns (two, three from 1400px; a group never
  splits), so a 100-card deck fits one screen; the card view keeps its grid.
- **Order within a group** (both views, `sortLines`): by mana value —
  nonlands from 0 up, then lands, then lines with no known mana value, each
  by name — or by name, from the toolbar's "Sort: mana value | name",
  remembered per browser (`fullpod.deckSort`; on a phone it stays beside
  the tabs, not in the ⋯ menu). Mana value is the default
  because that is how a Commander player reads a group.
- **Considering**: its own group under the deck in both views, muted; a
  card's sheet moves it between the boards (art, count and tags intact).
- **Undo a removal**: removing a line — the sheet's Remove, or − taking
  its count to zero, on either board — shows "Removed <name> · Undo" in a
  strip at the bottom of the editor for six seconds. Undo puts the exact
  line (count, printing, tags) back on the board it left, where it was in
  the list; if the name was added again meanwhile, the copies join that
  line. A card made commander meanwhile keeps its copy in the command
  zone, one of the 100: Undo returns only the copies beyond it (none, for
  a singleton), where it used to put the commander back in the deck too.
  One slot: a new removal replaces the pending one, and the strip goes
  when the editor closes. A removal used to be final — the way back
  was searching the card again, and its art and tags were gone. "Remove as
  commander" and ⇄ Considering are not removals (the card stays in the
  list) and offer no Undo.
- **Tags**: a chip row on the card sheet — type one and ↵ or `,`; existing
  tags in the deck are suggested; tags go with the name on every board.
  With any tag in use, a row above the groups filters both views to one tag.
- **Mana curve**: histogram of nonland cards by mana value (0–7+) with the
  average (the average in its tooltip on a phone), in the summary strip;
  client-side from `cardInfo`.
- **✎ Edit as text** (Moxfield-style bulk edit): the whole list as
  `1 Name (SET) NUM #tag` lines, the commander last, + a `Considering`
  section. Its hint says the commander goes last with the blank line before
  it optional, because a list whose last line is a legendary creature gets
  it as the commander either way ("Import, validation, export"). Apply parses via `POST /api/decks/parse`, keeps the chosen art
  for lines that didn't re-specify a printing, and flags unknown names.
- **Moxfield**: Link Moxfield (a prompt for the link; needs a saved deck),
  and for a linked deck `Moxfield ↗` — the hyperlink out — and Unlink. That
  is all of it: nothing fetches. "The Moxfield link" above.
- **Delete deck**: at the end of the toolbar (last in the ⋯ menu on a
  phone), behind a confirm; back to the
  Decks tab afterwards.
- **Unsaved work**: with the list or plan edited since the last save (or a
  new deck with cards that was never saved), Save turns primary with a
  leading dot; "← Decks" asks "Leave without saving?" before going, and a
  `beforeunload` handler makes the browser ask before the tab closes or
  reloads. With nothing unsaved, "← Decks" leaves at once and Save looks
  as it always did. What "unsaved" compares is every board's counts,
  names, chosen printings and tags — choosing art or "Default art" counts,
  as Save stores it (the first version left the printing out). Until
  2026-10-14 nothing marked or guarded edits, so leaving dropped them
  without a word. Limit: a rename alone isn't counted — the name isn't
  part of what "unsaved" compares.
- **Printings**: an "art" badge per line opens a grid of thumbnails
  (`GET /api/cards/{oracle_id}/printings`, out of the index's `printings`
  table — no Scryfall call; until 2026-09-18 `printings.py` fetched them
  lazily from the search API and cached them 7 days); the first is the
  default art, "Default art" clears. A pasted `(SET) NUM` gets its art the
  same way (`routes/decks._fill_printing_images`, one query; a printing the
  index doesn't carry — non-English, Arena-only — keeps the default). `DeckCard` carries optional
  `set_code` / `collector_number` / `image` / `image_small`. **A commander
  is a `DeckCard` too** (count 1; `Deck.commanders`, since 2026-09-18 —
  before that a list of names, so a commander had no art picker and a
  precon's `SB: 1 [SET:NUM]` commander lost its printing on clone): the
  commander's tile (the summary strip's) opens a sheet with the same
  "Choose art" as any card, the text editor writes `1 Name (SET) NUM`
  for it, and the `.dck`
  `SB:` line uses the chosen printing. Records and `POST /api/decks`
  bodies with bare names still load (`DeckCard.from_dict` upgrades on
  read); `DeckSummary.commanders` (lobby rows) stays names. In play your
  cards use your chosen art (`useCardReader` reads the seat deck's images,
  commander included). The seat deck is the one the board was opened with,
  else the one the record names on your `seat.joined` (`seatDeckId`):
  Rejoin and Resume from History open the board with only the game id, and
  before 2026-12-18 that left a rejoined game with default art, no deck
  token art and an empty rest-of-deck list. Limit: a guest's `seat.joined`
  names no deck, so a guest who rejoins from History in a new tab still
  gets default art.
  The board's image lookup takes the card's owner — the controller's name,
  or the board's `owner` field for a stolen permanent — and the chosen
  printing applies only to your own cards: an opponent's copy of a card
  you run shows the default art (2026-09-17). Limit: an opponent's deck's
  chosen printings are not shown (the client only reads your deck;
  [#6](https://github.com/narfman0/fullpod/issues/6)).
  **The reader shows the same printing the board does** (2026-09-20):
  the card sheet and the hover peek take their image from
  `useCardReader.imageOf` — `imageFor` with the owner found by searching
  the board's zones for the card's id (`card.owner` first) — and only
  fall back to the card cache's default art for a card with no board
  home. Before that `CardDetail` rendered the `/api/cards/by-name`
  record's image, so a card lifted with its chosen art and read with the
  default one.
- **Validation warnings** (`validation.warnings`, from load and save) are
  a "⚠ N issues" button in the summary strip (the warning itself when
  there is one); it opens a panel under the strip listing each warning on its own
  line, and Esc or a click elsewhere closes it. Until 2026-10-14 the list
  was only the button's hover title, which a phone never shows.
- **Off-color cards**: a mainboard card whose `color_identity` (from
  `cardInfo`) isn't within the commanders' combined identity is badged
  "⚠ off-color" in both views, like an unknown or unsupported card. It is
  computed client-side in a memo over the list and `cardInfo`, so the badge
  follows an edit before Save; no commander, or a commander or card with
  no card info yet, badges nothing (the server's warning stays the rule).
- **Unsupported cards** are badged "⚠ no engine" in both views.
- **✦ Strengthen** (your own saved deck) opens an LLM read of the list — an
  assessment and a few validated swaps you apply one at a time, then save
  like any other edit. Advice, never a generated deck: `docs/deck-strengthen.md`.
- **Duplicate** (toolbar, your own saved deck): the list, plan and
  Considering saved under a new id and opened — how "a version of your
  deck" to play against is made (`docs/ai-opponents.md` "Your own deck as
  the opponent's").
- **Gameplan** (third view button, beside Cards and List): below.

### Gameplan (2026-09-25)

It is your deck, so the plan an AI pilot follows when it plays it is
yours too. `Deck.gameplan` is free text on the deck record, saved and sent
like Considering (`POST /api/decks {gameplan}`: absent keeps what is
stored, `""` clears; a record from before reads as none; capped at
`gameplan.MAX_PLAN_CHARS`, 24k characters — the plan sits in the pilot's
cached prompt prefix on every call — and a 422 above). It goes with the
deck into a game: an AI seat handed this `deck_id` plays this plan and
generates nothing, exactly as a golden seat does; a deck with none falls
through to the cached or generated plan (`docs/ai-opponents.md`
"Gameplans"). `ai.gameplan` streams whatever the pilot was told, written
or generated, so the replay and the pilot log are honest about it.

- **The view**: a textarea (the plan's eight headings as the placeholder;
  "Start from the headings" pastes them), **✦ Generate** — the model's
  plan for the *stored* list written onto the deck, `POST
  /api/decks/{id}/gameplan`, the same call and cache a seat uses, so a list
  that already has one is free and a new list is one `gameplan`-tier call
  charged to you, ten an hour (`credits.md` "How often"; a refusal shows
  the server's sentence beside the button); it replaces the text after a
  confirm — **Clear**, and a
  word count. Generate is refused while card edits are unsaved (the plan is
  for the list as stored). Edits to the text save with Save; an unsaved
  plan counts as unsaved like an unsaved list.
- **Stale is visible, not fatal.** `gameplan_hash` is the list
  (`gameplan.decklist_hash`, no plan version in it, as a golden deck's)
  the plan was written or generated for; every deck response also carries
  `list_hash`, the list as it stands. New text is keyed to the current
  list; the *same* text saved over changed cards keeps the list it was
  for, so the view can say "⚠ Written for an earlier version of this list"
  and the seat still plays it as written — a plan that cites a card you
  cut is your call, as a golden plan is the reviewer's. Generate re-keys.
- **Read-only decks**: a golden deck's reviewed plan shows in the view
  (`AIDeckRecord.gameplan`) and comes with the copy when you Clone it,
  keyed to that list; a precon has none, and says so.
- **Strengthen reads it** as the deck's intent before the cached plan
  (`docs/deck-strengthen.md`).
- **Accuracy rules** (cite only listed cards, no invented combos) apply
  to the model's output, not to a person's text; the engine owns legality,
  so the worst a wrong plan does is play badly. Out of scope: sharing a
  plan across accounts, a plan on a precon, a plan per pilot tier.

### Opening a deck read-only

A deck that isn't yours opens in the same screen as a **view**
(2026-09-19, owner ask): the lobby's Decks tab lists the precons and the
generated decks under your own, and tapping a row opens it. `Deckbuilder`
takes a `source` — `{kind:"deck", deck_id} | {kind:"precon", precon_id} |
{kind:"ai_deck", deck_id}` — where the first is the editor and the other
two render the name, the strategy or archetype line, the commander(s), the
card panel (cards or list, the same tiles), the bracket estimate and the
validation warnings, and nothing that changes the list: no search panel,
no bulk edit, no −/+ or art controls, no Save. A precon is read with `GET
/api/precons/{id}`, a generated deck with `GET /api/ai-decks/{id}` — whose
commander is one of `cards` too, so the view lifts it out of the mainboard
the way `deck_gen.entries_to_deck` does. `web/src/Deckbuilder.test.tsx`
holds the gate: a precon renders none of those controls and has Clone and
Play, and one of your decks has them (`docs/web-tests.md`).

The view carries the two things you can do with someone else's list:

- **Clone** — `POST /api/decks {precon_id}` or `{ai_deck_id}`, named
  "<name> (copy)" — and the screen reopens as that copy in edit mode:
  cloning leaves you looking at your own deck, not back in the grid.
- **Play** — the new-game wizard with this deck in your seat (`{seat:
  {precon_id}}` or `{seat: {ai_deck_id}}`, the generated-deck seat being
  new: `routes/games.py` plays the record's own `.dck`). Playing *against*
  a deck stays the wizard's Opponents step, which already lists precons
  and generated decks.

### Token art

A generated token ("Elemental Token") isn't a deckbuildable card (the
index skips token layouts), and a token's name alone isn't a key (the same
name reprints across sets/colors/power/toughness). `token_art.py` indexes
every token print in the `default_cards` bulk (a seeded artifact of its own —
`preprocess.py token-art`, built into the data image; `docs/derived-data.md`)
grouped by signature (name, plus power/toughness for a
creature token), and resolves the oldest print as the system default —
`GET /api/tokens/art`, public like `by-name` (no user data in a token's art).
The signature drops XMage's ` Token` suffix ("Beast Token" → `beast|3/3`):
Scryfall names the same print "Beast", and 673 of the fork's 782 token
classes carry the suffix — until 2026-09-18 the rule kept it, so 79 tokens
matched and every other one rendered as the text tile. The lookup asks
with the token's *printed* power/toughness — the board sends those beside the current pair as
`base_power`/`base_toughness` (the token as created, `PermanentView`'s
`original`; `pin/2026-09-19b`), so a Beast under an anthem still resolves
the 3/3 print instead of the 4/4 one's art or the text tile. An older
replay and a non-creature token (Clue, Treasure) carry neither, and the
current pair stands in.

Two overrides layer on top, deck winning: your account's standing pick
(`UserStore.token_art`, `POST /api/me/token-art` — a "how I like my tokens to
look" preference, so unlike chosen printings it applies to every token you
see, not just your own), and a deck's own pick for a token it makes
(`Deck.token_art`, `POST /api/decks/{id}/token-art` — tokens aren't decklist
lines, so this is its own signature-keyed map, not a `DeckCard` field). Set
from the reader sheet the first time you actually see the token in a game
(`CardSheet`'s "Token art" picker), not hunted for in the deckbuilder
beforehand. A copy (`copy: true`) is a different, smaller case: its name is
a real printed card's name, so default art already resolves for it.

A pick names a print — the signature, set and collector number the picker
offered (`GET /api/tokens/art`) — and what is stored is that print as the
index has it (`TokenArtIndex.choice`, `routes/cards.stored_token_art`): the
request's own image URLs are never kept, and a pick that is no print of a
known signature is a 422 (#122). So a stored override is a real signature
and Scryfall's own URLs, about 200 bytes. Each map keeps at most 50 picks
(`token_art.MAX_OVERRIDES`, `set_override`): a re-pick moves to the newest,
and past the cap the oldest pick goes back to the default. A map saved
under the earlier cap of 300 loads as it is and is trimmed by its next
pick. Every pick is its own small request, so the cap is on the count, not
the body (#118).

## Engine-supported cards

`xmage_cards.py` derives the implemented-card list from the engine's
`SetCardInfo(...)` lines — the live ones: a commented-out line
(`//cards.add(new SetCardInfo("Psychic Paper", …`) is a card someone
started and shelved, and 250 of those counted as implemented until
2026-09-17 — minus each set's own `unfinished` list where the file
applies one (`cards.removeIf(… unfinished.contains …)`: SOC, SOS, FRA), then
subtracts XMage's hidden mutate list (`ExpansionSet.HIDE_MUTATE_CARDS` /
`MUTATE_CARD_NAMES`) — all of these are in the set files but never reach
the card DB, so the engine answers "Card not found" for them (cache v4;
names with escaped quotes such as `Kongming, "Sleeping Dragon"` are
handled). `validate()` reports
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
a game starts. Every bundled precon is clean by construction ("Precons").
