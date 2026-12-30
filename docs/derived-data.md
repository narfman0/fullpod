# Derived data — design (as built, 2026-09-15; one upstream and a data image, 2026-09-18; coverage proved at build time, 2026-09-19; caches and curated tables, 2026-10-01)

Everything the product knows about cards is derived from something else. This
records what is derived, by what, and the one rule that matters: **each
artifact has exactly one derivation.** Code: `server/src/fullpod_server/
preprocess.py`, `scryfall.py`, `card_data.py`, `token_art.py`,
`xmage_cards.py`; `Dockerfile.oracle`, `.github/workflows/oracle.yml`.

## One upstream: Scryfall's `default_cards` bulk

Every card fact comes out of one file, Scryfall's `default_cards` JSONL: every
printing of every card, in English or the printed language when a card exists
in only one (~118k printings, ~630 MB unpacked, ~90 MB gzipped off their CDN).
Fetching it is `GET /bulk-data` for the listing, then the file — **two
requests, and the only two the product makes to `api.scryfall.com`**
(`scryfall.py`, which paces them and waits out a 429). Nothing at runtime
calls Scryfall: the running box only hotlinks `image_uris` (plan §07).

Why this dataset and not the others (owner decisions, 2026-09-18):

- Not `oracle_cards` (one representative print per card, what the index was
  built from until 2026-09-18): it carries no printings and no tokens, so the
  art picker and the token art each walked the paged search API instead —
  ~22 requests per image build and two more kinds at runtime, and the day
  two promotions in a row died on a 429 from a shared builder IP was the day
  that stopped. The one thing `oracle_cards` gave us, Scryfall's choice of
  representative print, is now our own rule (`card_data.printing_order`).
- Not `all_cards` (every language, ~2 GB): the product is English-only for
  now. The 29 flavor-name aliases that exist only on non-English printings
  ("Godzilla, König der Monster") are the whole difference, and not wanted.

## Seeded artifacts (built ahead of time, read-only at runtime)

| artifact | upstream | built by | where | override |
|---|---|---|---|---|
| `default-cards.jsonl` | Scryfall (`/bulk-data`, CDN) | `preprocess.bulk()` → `scryfall.download` | data image; `make data` | `FULLPOD_CARDS_BULK` |
| `flavor-names.json` | the bulk's `flavor_name` printings | `preprocess.flavor_names()` | data image | `FULLPOD_FLAVOR_NAMES` |
| `token-art.json` | the bulk's token prints | `token_art.token_prints_from_bulk()` | data image | `FULLPOD_TOKEN_ART` |
| `cards.sqlite3` | the bulk + the alias file | `CardIndex.build()` | app image | `FULLPOD_CARD_DB` |
| `xmage-cards.txt` | the engine checkout's `SetCardInfo(...)` lines | `xmage_cards.implemented_cards()` | app image | `FULLPOD_XMAGE_CARDS` |

One entry point builds all of them — `python -m fullpod_server.preprocess
[artifact…] [--force] [--bulk PATH]`, wrapped as `make data` — and both images
run the same module. Each artifact gets a `<stem>.meta.json` beside it: source,
row count, generator, `built_at`, and `source_modified` — for the bulk and
everything derived from it, Scryfall's `updated_at` for that snapshot, so the
four card-data artifacts on a box all name the same date.

None of them is committed. The alias file in particular is a compilation of
other companies' trademarks (Secret Lair, Final Fantasy, Lord of the Rings,
Avatar, Marvel, Fallout, Warhammer) and goes stale with every crossover set:
generating it is both the legally cleaner and the more correct option. The
server degrades rather than failing when one is missing — no alias file means
no flavor names, which is how the product behaved before they existed.

## The data image: `ghcr.io/narfman0/fullpod-oracle`

Card data has its own lifecycle, separate from deploys (owner decision,
2026-09-18). `Dockerfile.oracle` builds an image holding the bulk at
`/oracle/default-cards.jsonl` and the two code-independent seeds at
`/seed/` (flavor names, token art, with manifests). It copies in only the
generator's own modules — all stdlib, no venv — so it is built by the code at
HEAD and keyed on nothing else in the tree, always `--no-cache`: a fresh
snapshot by definition. Tags: `latest`, which deploys consume, and the build
date, to pin or roll back if a bad one lands.

Two producers, one consumer:

- `.github/workflows/oracle.yml` — weekly (Mondays 11:17 UTC, after Scryfall's ~09:00 UTC regeneration) and on demand, pushes
  with the repo's `GITHUB_TOKEN`. A Scryfall 429 fails *this* run and nothing
  else: a red badge, and `latest` stays at the last good snapshot. It builds
  from `deploy/dev`, not `main`: the generator's modules make the card text
  and token-art URLs every deploy builds from, so they are the promoted
  ones, never an agent's commit on `main` that no promotion let through
  (#131). A generator change reaches the image at the first weekly run after
  its promotion (or Run workflow then).
- `make oracle-push` — the same Dockerfile and tags from a laptop, after a
  one-time `podman login ghcr.io`. `make oracle` alone builds it locally,
  which is also how a laptop `make image` gets one without pulling.
- The app image (`Dockerfile`) does `FROM ghcr.io/narfman0/fullpod-oracle:latest
  AS oracle`, `COPY --from=oracle /seed/`, and bind-mounts `/oracle` to build
  the card index. BuildKit (Depot, on a promotion) re-resolves `latest`
  against the registry on every build; podman does not, so `make image`
  passes `--pull=newer`. A new snapshot busts only the two layers that read
  from it — the seed copy and the card index, about a minute.

The image is **public**: `FROM` a public image is zero-config for Depot and
podman alike, and everything in it is free data — oracle text, printings,
token names and Scryfall URIs — except `flavor-names.json`, the 53 KB alias
compilation above. Publishing it generated and unreviewed in an image is the
same posture as generating it on every build was: not committed, not curated,
derived by a program from Scryfall's data (owner decision, 2026-09-18).

The card index stays in the app image because its schema is the server's
(`card_data.SCHEMA_VERSION`): the data image is code-independent; the index
is not. If the seed file formats ever change (`"version": 1` in both), bump
the generator, publish the data image first, then the server.

Reproducibility is deliberately traded away: the same commit deployed twice can
ship different card data. If that ever matters, a digest pin in a file is the
same mechanism as `engine/mage.pin` — one file, nothing else changes. Not now.

## The card index: every printing, one ordering rule

`cards.sqlite3` is one row per card (oracle id) for search and lookup, plus a
`printings` table — every English printing Scryfall carries for paper or MTGO
(~100k rows), with the columns the art picker shows — indexed by card and by
`(set, collector number)`. Two runtime paths read it that used to call
Scryfall: `GET /api/cards/{oracle_id}/printings` (the picker; was a paged
`/cards/search` per card with a 7-day disk cache) and the `(SET) NUM`
references in a pasted Moxfield list (`routes/decks._fill_printing_images`;
was a POST to `/cards/collection`). Both are now one SQL query. A printing the
index doesn't carry — non-English, Arena-only — resolves to nothing, and the
card keeps its default art, as an unknown identifier always did.

What is kept: `lang == "en"`, and `games` including `paper` or `mtgo`. That
drops Arena-only Alchemy rebalances (`A-` names, their own oracle ids, never
Commander cards) and the odd single-language non-English promo; MTGO-only
prints stay because a few cards XMage implements exist nowhere else in
Scryfall's data (`"Name Sticker" Goblin`). The `cards` table is **not**
filtered by Commander legality: import and validate use it to say "not
legal" rather than "unknown card", and XMage implements plenty that is not
legal.

`card_data.printing_order` is the one rule, used twice: it orders the
picker, and the first printing is the card's default art — so the default is
always the picker's top option. Tiers, then newest first within a tier, ties
on set and collector number:

0. plain — a real set, black border, no showcase/extended/inverted frame
   effect, no promo or crossover marking, not full-art or textless
1. a special treatment — Secret Lair (`box`), Un-sets, borderless, showcase,
   Universes Beyond crossover art
2. promos
3. digital-only prints (MTGO art)
4. oversized and minigame memorabilia
5+ anything whose image Scryfall hasn't got yet (a preview placeholder)

Checked against Scryfall's own representative prints on 2026-09-18: Derevi,
Rhystic Study and Dauthi Voidwalker agree; Sol Ring and Command Tower pick
the newest plain Commander-precon printing where Scryfall picked a
crossover. When someone dislikes a default, the rule is the place to tune —
it is code, tested (`tests/test_card_data.py`), and the change shows up in
the picker's order too.

## Coverage: the engine list and the card index agree

Two artifacts are derived from different upstreams on different clocks —
`xmage-cards.txt` from the engine checkout at `engine/mage.pin`, which moves
with every engine change, and `cards.sqlite3` from a bulk the oracle workflow
republishes weekly. Scryfall is always ahead of XMage, so the direction that
breaks is the other one: an engine that implements a set this snapshot
predates ships names that resolve nowhere, and import, validate and the board
each find that out separately, at runtime, in front of a player.

`python -m fullpod_server.preprocess coverage` is the proof, run where the two
meet: the last step of `make data`, and its own layer in the app image. Every
name in the engine card list goes through `CardIndex.get` — the same lookup
the product uses, so flavor names, face names and folded spellings all count —
and anything that resolves nowhere fails the build, naming the cards.

The allowlist is two of XMage's own set types, not a list of names
(`xmage_cards.OFF_SCRYFALL_SET_TYPES`): `CUSTOM_SET`, the unofficial sets it
ships (a fan-made Star Wars set, the Arena tutorial cards — Scryfall has never
heard of them), and `MAGIC_ARENA`, the Alchemy rebalances and new-player decks
(Scryfall has those; the index drops printings that are neither paper nor
MTGO — `_keep_printing`). A name a real set also implements is never excused.
At the 2026-09-18 pin and snapshot that is 387 of 32,059 names. Classifying
them reads the engine's set files, which is why the image bind-mounts the
engine stage again for this step and passes `--strict`: a run that cannot tell
an unofficial set from a real gap would quietly stop being a gate.

The first run found three cards, in real sets, that XMage implements and the
index could not resolve: `With Great Power . . .`, `Set Phasers to . . .` and
`Ratonhnhaké꞉ton` — Scryfall's spaced ellipsis and modifier-letter colon,
which the engine writes as `...` and drops entirely. `fold_name` folds both
now, the way it already folds diacritics; until it did, a deck holding one of
those three was refused as a card the engine doesn't have.

The 1.4.62 pin (2026-10-05) found two more, and failed its first deploy on
them: `I'm a Doctor, Not a ...`, where the engine puts a space before its
own ellipsis (`fold_name` drops it), and Case of the Lost Witness, printed
only in Alchemy and in Mystery Booster Commander Edition — a paper
`SUPPLEMENTAL` set in XMage, an Arena-only one on Scryfall. The allowlist
gained one set code for that (`xmage_cards.OFF_SCRYFALL_SET_CODES`), for
a set the two upstreams disagree is paper.

The 1.4.64 refresh (2026-12-30) could not land for one card. Upstream listed
Turbulent Fields from a preview of a Commander set due 2027-02-05, and
Scryfall did not carry it yet: an engine ahead of the card data, but for a
card nobody can own. Since then (owner decision, 2026-12-30) a name that only
a set not yet out implements is waited for, not failed
(`xmage_cards.unreleased_cards`): the check prints it with its set and date on
every run and counts it apart, as `unreleased`. The rule is narrow on purpose:

- The clock is the day of the check, never the snapshot's date. A stale
  snapshot does not excuse a set that has come out since, which is the gap
  the check exists for.
- A name a released set also implements is never waited for; a reprint in an
  early set is a card people own today.
- A set whose date cannot be read counts as out.

A deck that names such a card is refused at import as an unknown name, like
any misspelling, and the deck generator draws its pool from the card index,
so it never offers one. Known limit: a name the two upstreams spell differently is
not caught while its set is unreleased; the first build that runs the check
on or after the release date fails on it instead, whatever that build was
for. The cure is the
one above (`fold_name`, or the allowlist), a few weeks later than it could
have been.

The counts ride on the engine card list's own manifest (`coverage`:
implemented, resolved, off_scryfall, unreleased, checked_at), so `/api/status.version.data`
carries them and the Admin Health "Now" heading shows `cards 31,672/32,059`
next to the commit, the engine pin and the card data's snapshot date — the pin
and the snapshot moving together, on one line.

## Why one derivation per artifact is the rule

The image used to re-derive the engine-card list with a shell grep in the
Dockerfile instead of calling `xmage_cards.py`. Java escapes quotes inside
string literals, so `SetCardInfo("Henzie \"Toolbox\" Torre", …)` came out of
the grep as `Henzie \`. Six real cards were missing from the deployed list —
`Henzie "Toolbox" Torre`, `Kongming, "Sleeping Dragon"`, `Pang Tong, "Young
Phoenix"`, `Miles "Tails" Prower`, `"Name Sticker" Goblin`, `"Ach! Hans,
Run!"` — and a deployed box refused any deck containing one with 422 "the game
engine doesn't have it", for cards XMage implements fine. The grep also skipped
the hidden-mutate subtraction (a no-op at the current pin, not at the next).

The fix is structural, not a better regex. The engine stage keeps its Java
sources; a second stage (`engine-slim`) strips them for shipping; the runtime
stage bind-mounts the unstripped tree and runs our own function against it, so
the image and the dev box cannot disagree. `tests/test_preprocess.py` pins
this: it runs the old shell derivation against a fixture and asserts it loses
names the real one keeps. The same shape now holds for card data: the data
image runs `preprocess.py`, not a copy of it.

## Staleness

Each seeded artifact decides its own freshness, and the rules differ because
the upstreams differ: the bulk is present-or-absent (`--force` re-downloads);
the card index compares the bulk's mtime and the schema version stamped in
`PRAGMA user_version`; the engine list compares the set sources' mtime and a
header line naming the derivation version; the alias file and token art have
no freshness signal of their own (rebuilt when asked; a new set is the only
thing that dates them — which the weekly data image covers).

Prod has no bulk at runtime (it is bind-mounted at build, never shipped), so a
runtime rebuild is impossible by design — `_needs_rebuild()` keeps the existing
DB when the source is gone, but logs an error naming the fix if that DB's
schema predates the running code. The `COPY server/src` layer invalidates the
card-index layer whenever server code changes, so the mismatch can't survive a
deploy; the log exists because that is a property of layer ordering, not a
guarantee.

Since 2026-09-16 the manifests are read: `preprocess.provenance()` collects
each seeded artifact's `.meta.json` (source, `source_modified`, rows,
built_at; `null` when an artifact has no manifest) once at startup and
`/api/status.version.data` reports it; the Admin Health "Now" heading shows
the card data's snapshot date ("card data 2026-09-18") next to the commit and
engine pin, and flags it once it is more than 30 days old — the one product
signal that the oracle workflow has been quietly red, since a failing data
build never touches a deploy.

## Lazy artifacts are caches (owner decision, 2026-10-01)

Three things are generated on demand rather than seeded: gameplans
(`gameplan.py`, the `gameplans` collection keyed by decklist hash), AI decks
(`deck_gen.py`, the `ai_decks` collection the registry filled before
generation stopped being a player-facing feature) and the engine's own H2
card database (`prewarm.py` builds it into the image under
`Mage.Player.Seat/db`; the engine copies it into
`$FULLPOD_HOME/engine/seat/db` on every boot, `engine.md` "The engine's
files"). They are per-deck or
per-engine-version, so there is no single build step to attach them to, and
they stay on their runtime paths. Printings were one of these until
2026-09-18; they are seeded now (above).

They are **caches**, not artifacts: no `.meta.json`, no provenance in
`/api/status`, no eviction and no size bound. Any of them can be deleted and
is regenerated by what made it — a gameplan by the next seat that needs one
(`gameplan.get_or_generate`, a Sonnet call), the H2 database by the engine's
next boot (or `prewarm` at the next image build), and an AI deck by a draft
(`deck_gen.generate_ai_deck`, which no route calls any more: the opponents
a table gets come from the golden registry first, `golden-decks.md`). The
seeded artifacts above earn their manifest because a stale one is wrong in
front of a player and nothing else says so; a cache entry is either current
for its key or rebuilt, and the key (the decklist hash, the engine pin)
already says what it was built from. Known limits: deleting an AI deck
loses that deck — a re-draft is a different deck, not the same one — so a
seat or a clone that named its id stops resolving; and nothing bounds the
collections, which at one entry per deck has not mattered yet.

What is *not* a cache, though it looks like one: a golden deck's reviewed
gameplan (`server/data/golden/*.json`, the record itself —
`golden-decks.md`) and a plan a player writes onto their own deck
(`decks.Deck.gameplan`). Neither is regenerated; both are someone's work.

## Curated card-name tables stay in source (owner decision, 2026-10-01)

A few card-name lists live in code rather than in derived data:
`brackets.MASS_LAND_DENIAL` and `brackets.EXTRA_TURNS` (what the bracket
rules and the estimator read), and `deck_gen.FAST_MANA` (what a bracket 1–2
draft's pool leaves out). They are the same class of checked-in card data
the alias file was, but not the same thing: the alias file was a pure
derivation of Scryfall's data, and so is generated rather than committed;
each of these tables is a judgement call — which cards count as mass land
denial or as fast mana for a precon-level table — that no field in the bulk
answers. So they stay in source, reviewed like code: a change is a commit
that says why, and the bracket tests (`tests/test_deck_gen.py`) exercise
them. The one derivation rule above does not apply to them, because
nothing derives them. A name that Scryfall renames is the known limit: the
tables match by name and nothing flags one that stopped resolving.
