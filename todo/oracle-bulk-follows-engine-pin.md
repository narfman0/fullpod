# Card data covers the engine: prove every implemented card resolves, and surface it

Two derived inputs meet in the image (`docs/derived-data.md`): the engine's
implemented-card list (`xmage-cards.txt`, from the checkout at
`engine/mage.pin`) and the card index (`cards.sqlite3`, from Scryfall's
`default_cards` bulk via the `fullpod-oracle` data image). They are refreshed
independently: the pin moves with every engine change — now on its own, when
upstream releases (`docs/engine-refresh.md`) — while the data image is
published weekly by the oracle workflow. Scryfall is always ahead of XMage
and a weekly snapshot is always ahead of the engine's pin in practice, so the
old item 1 here (re-download the bulk when the pin moves) is moot since
2026-09-18; what is still missing is the *proof* — a new engine that
implements a set the current snapshot predates would have names that resolve
nowhere (import, validate, the board), and nothing goes red.

Wanted:

1. **Prove coverage at build time.** After both artifacts are seeded, a
   `preprocess` check: every name in `xmage-cards.txt` resolves in the card
   index (through the alias file for flavor names), with a short allowlist
   for what XMage implements and Scryfall does not carry the same way
   (playtest/un-cards, tokens — find out what actually misses before
   allowing anything). Fail the image build on a miss, naming the cards;
   the same check runs in `make data` on a dev box. This is the check
   `todo/derived-data-open.md` wanted for the alias file's age, generalised.
2. **Surface it.** `/api/status.version.data` already carries each
   artifact's manifest; add the coverage count (cards implemented / cards
   resolved) so the Health heading shows the two moved together.

Not in scope: the CI pin job (`engine-pin.yml`) — it has no bulk,
deliberately; the image build is where the two meet.
