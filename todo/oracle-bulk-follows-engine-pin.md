# Card data follows the engine: refresh the oracle bulk when the pin moves, and prove it covers the engine's cards

Two derived inputs meet in the image (`docs/derived-data.md`): the engine's
implemented-card list (`xmage-cards.txt`, from the checkout at
`engine/mage.pin`) and the card index (`cards.sqlite3`, from Scryfall's
oracle bulk). They are refreshed independently: the pin moves with every
engine change — now on its own, when upstream releases
(`docs/engine-refresh.md`) — while the bulk is an image layer re-fetched
only when someone bumps `ORACLE_REFRESH` in the Dockerfile (`2026-09-15`
today). Scryfall is always ahead of XMage, so the one way this fails is a
new engine that implements a set the cached bulk predates: those names
resolve nowhere (import, validate, the board), and nothing goes red.

Wanted:

1. **Key the bulk on the pin.** The `oracle` stage's cache key becomes the
   engine pin — `COPY engine/mage.pin` into that stage before the download
   (the engine stage already does; `ARG MAGE_PIN` is only the by-hand
   override) — so a pin bump re-downloads the bulk (~200 MB, Scryfall
   republishes daily) and an unchanged pin keeps the layer. Keep `ORACLE_REFRESH` as the by-hand override for a
   refresh with no engine change (a Scryfall correction, a new alias).
   The `scryfall-seeds` stage (flavor names, token art) shares that key
   since 2026-09-18 and should follow the same move — a new engine set
   brings new tokens too.
2. **Prove coverage at build time.** After both artifacts are seeded, a
   `preprocess` check: every name in `xmage-cards.txt` resolves in the card
   index (through the alias file for flavor names), with a short allowlist
   for what XMage implements and Scryfall does not carry the same way
   (playtest/un-cards, tokens — find out what actually misses before
   allowing anything). Fail the image build on a miss, naming the cards;
   the same check runs in `make data` on a dev box. This is the check
   `todo/derived-data-open.md` wanted for the alias file's age, generalised.
3. **Surface it.** `/api/status.version.data` already carries each
   artifact's manifest; add the coverage count (cards implemented / cards
   resolved) so the Health heading shows the two moved together.

Not in scope: refreshing the bulk on a schedule with no engine change
(still the by-hand override), and the CI pin job (`engine-pin.yml`) — it
has no bulk, deliberately; the image build is where the two meet.
