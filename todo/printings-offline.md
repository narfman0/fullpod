# Printings come from the card index, not Scryfall's API: the running box makes no API call at all

Two runtime paths still hit `api.scryfall.com` (`printings.py`):
`fetch_printings` walks `/cards/search?q=oracleid:…&unique=prints` when
someone opens the art picker (`GET /api/cards/{oracle_id}/printings`,
7-day cache per oracle id in the `printings` document collection), and
`resolve_printing_images` POSTs `/cards/collection` to turn a pasted
Moxfield list's `[SET:NUM]` references into images (`routes/decks.py:38`).
Owner decision (2026-09-18): eliminate both. Every field they return is on
every printing object in Scryfall's `default_cards` bulk, so the card index
carries the printings and the API code goes away. Afterwards the box's
only Scryfall traffic is the browser hotlinking `image_uris` — the legal
posture (plan §07) and nothing else.

English only (owner, 2026-09-18): other languages are not supported now,
so `default_cards` (~450 MB, every printing in English or the printed
language when a card exists in only one) is the whole source. Not
`all_cards` (2 GB, every language) and not `oracle_cards` (one
representative print per oracle id, Scryfall's choice — see "Ordering").

## The index: a `printings` table, and the bulk changes

`CardIndex.build()` (`card_data.py`) streams `default_cards.jsonl` once
instead of `oracle-cards.jsonl`:

- **Keep a printing** only if `lang == "en"` and `"paper" in games`;
  skip `_SKIP_LAYOUTS` as now. This drops Arena-only Alchemy rebalances
  (own oracle ids, never Commander cards), MTGO-only promos and the odd
  single-language non-English promo — roughly 100k printings survive.
- **`printings` table**: `(oracle_id, set_code, collector_number,
  set_name, released_at, image, image_small, promo, digital, full_art,
  frame_effects, border_color, finishes, artist)` — the columns
  `printings._compact` returns today, so the API shape (`shapes.Printing`)
  does not change. Indexes on `oracle_id` and `(set_code,
  collector_number)`. ~30–40 MB on top of today's 29 MB `cards.sqlite3`.
- **`cards` row per oracle id = the first printing in the ordering**
  (below): its `image`, `image_small`, `set_code`, `collector_number`
  become the card's default art. Today that choice is Scryfall's
  (`oracle_cards` picks the representative print); now it is ours, and
  it is the same rule the picker lists by, so the default art is always
  the top option in the picker — one rule, visible.
- **Do not filter the `cards` table by Commander legality.** Import and
  validate use the index to say "not legal" rather than "unknown card",
  and XMage implements plenty that is not legal.
- `SCHEMA_VERSION` 4 → 5; the staleness check already rebuilds on a
  mismatch and logs the fix.

## Ordering (the one heuristic we own)

Regular printings first, newest first, deterministic:
`(promo, digital, set_type in {memorabilia, minigame}, -released_at,
set_code, collector_number)` ascending — i.e. non-promo paper cards from
real sets, latest release, ties broken by set and number. Same ordering
for the picker (`fetch_printings` returns newest first today) and for the
default row. When it disagrees with Scryfall's pick someone will see it
as the default art; that is the trade for not downloading a second
dataset, and it is tunable in one place.

## `printings.py` afterwards

- `PrintingsCache.get(oracle_id)` → `CardIndex.printings(oracle_id)`, a
  query. `CACHE_TTL`, the `printings` document collection, `SEARCH`,
  `COLLECTION`, `_fetch_json`, `fetch_printings` and `USER_AGENT` are
  deleted; `services.printings` becomes the index (or goes away and the
  route calls `svc.cards`).
- `resolve_printing_images(pairs)` → one `SELECT … WHERE (set_code,
  collector_number) IN (…)` — chunking by 75 was the API's limit, not
  ours. A `[SET:NUM]` the index does not know (a non-English or
  digital-only print pasted from Moxfield) resolves to nothing, exactly
  as an unknown identifier does today; the import falls back to the
  card's default art as it does now.
- Tests: the existing stubbed-fetch tests become fixture-bulk tests
  (`_card_row`/`_face_rows` already have those); one asserts the default
  row is the picker's first entry; one asserts a digital-only printing is
  absent from both.

## Where the bulk comes from

Independent of `todo/scryfall-data-image.md` — this can land first:
switch the `oracle` stage's download (`Dockerfile`, `bulk-data` type
`oracle_cards` → `default_cards`) and `make data` / `card_data.
_default_oracle()`'s expected filename; `flavor-names --bulk` and a
`token-art --bulk` (that todo describes the reader) can then run against
the same file in the same build, and the `scryfall-seeds` stage's API walk
is retired here or there, whichever lands second. The data image, when it
comes, ships `default_cards.jsonl` and nothing else as raw input.

## Docs to update

`docs/decks.md` ("Printings" — no longer lazy or fetched; the art badge
reads the index), `docs/derived-data.md` (seeded artifacts table:
`cards.sqlite3` now from `default_cards` and carries printings; the lazy
"printings (7-day TTL)" row goes), `docs/deploy-fly.md` §5c (image size
+~40 MB; the bulk is `default_cards`), `todo/derived-data-open.md` (the
printings cache was one of its unmodelled lazy artifacts — one fewer).
