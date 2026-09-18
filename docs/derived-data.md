# Derived data — design (as built, 2026-09-15)

Everything the product knows about cards is derived from something else. This
records what is derived, by what, and the one rule that matters: **each
artifact has exactly one derivation.** Code: `server/src/fullpod_server/
preprocess.py`, `card_data.py`, `xmage_cards.py`.

## Seeded artifacts (built ahead of time, read-only at runtime)

| artifact | upstream | built by | override |
|---|---|---|---|
| `xmage-cards.txt` | the engine checkout's `SetCardInfo(...)` lines | `xmage_cards.implemented_cards()` | `FULLPOD_XMAGE_CARDS` |
| `flavor-names.json` | Scryfall printings (`has:flavorname`) | `preprocess.flavor_names()` | `FULLPOD_FLAVOR_NAMES` |
| `cards.sqlite3` | Scryfall oracle bulk + the alias file | `CardIndex.build()` | `FULLPOD_CARD_DB` |
| `token-art.json` | Scryfall token prints (`layout:token`) | `preprocess.token_art()` | `FULLPOD_TOKEN_ART` |

One entry point builds all four — `python -m fullpod_server.preprocess
[artifact…] [--force]`, wrapped as `make data`. The image runs the same module
and writes into `/opt/fullpod/seed`; a dev box writes into `~/.fullpod`. In
the image the two Scryfall-API seeds (`flavor-names.json`, `token-art.json`)
are built in their own stage keyed on `ORACLE_REFRESH`, the other two below
`COPY server/src` (`deploy-fly.md` §5c) — so a server edit rebuilds the
engine-card list and the card index, and nothing calls Scryfall. Each artifact gets a `<stem>.meta.json` beside it recording
upstream, row count, generator and build time — nothing consumes it yet, but it
is what makes "is this stale, and from which bulk?" answerable at all.

None of the four is committed. The alias file in particular is a compilation
of other companies' trademarks (Secret Lair, Final Fantasy, Lord of the Rings,
Avatar, Marvel, Fallout, Warhammer) and goes stale with every crossover set:
generating it is both the legally cleaner and the more correct option. The
server degrades rather than failing when one is missing — no alias file means
no flavor names, which is how the product behaved before they existed.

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
names the real one keeps.

## Staleness

Each seeded artifact decides its own freshness, and the rules differ because
the upstreams differ: the card index compares the oracle file's mtime and the
schema version stamped in `PRAGMA user_version`; the engine list compares the
set sources' mtime and a header line naming the derivation version; the alias
file has no freshness signal at all (it is rebuilt when asked, and a new
crossover set is the only thing that dates it).

Prod deletes the oracle bulk after seeding, so a runtime rebuild is impossible
by design — `_needs_rebuild()` keeps the existing DB when the source is gone,
but logs an error naming the fix if that DB's schema predates the running code.
Today the `COPY server/src` layer invalidates the seed layers whenever server
code changes, so the mismatch can't survive a deploy; the log exists because
that is a property of layer ordering, not a guarantee.

Since 2026-09-16 the manifests are read: `preprocess.provenance()` collects
each seeded artifact's `.meta.json` (source, `source_modified`, rows,
built_at; `null` when an artifact has no manifest) once at startup and
`/api/status.version.data` reports it. `built_at` is nearly useless for the
card index in the image — its layer follows `COPY server/src`, so it is the
last deploy — which is why it also records `source_modified`, the oracle
bulk's download time; that is what the Admin Health "Now" heading shows
("oracle bulk 2026-09-15") next to the commit and engine pin. Card data still only refreshes
when `ORACLE_REFRESH` is bumped (`deploy-fly.md` §5c); this makes that age
legible from outside rather than automatic.

## Lazy artifacts (fetched or generated on demand, not here)

Printings (`printings.py`, 7-day TTL per oracle id), gameplans
(`gameplan.py`, keyed by decklist hash), AI decks (`deck_gen.py`, kept
forever) and the engine's own H2 card database (`prewarm.py`, built into the
image) are per-card, per-deck or per-engine-version. They have no single build
step to attach to and stay on their runtime paths; they are listed here so the
inventory is complete.
