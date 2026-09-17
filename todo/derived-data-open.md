# Derived data: what is still open

Landed 2026-09-15 (design record: `docs/derived-data.md`): one entry point
(`python -m fullpod_server.preprocess`, `make data`) builds the three seeded
artifacts; the image calls it instead of re-deriving the engine card list
with a shell grep, which had silently dropped six real cards (`Henzie
"Toolbox" Torre` among them) from every deployed box; `flavor-names.json`
is generated, not committed; each artifact writes a `.meta.json` with its
upstream, row count and build time; a seeded card index whose schema
predates the running code now logs an error naming the fix.

- ~~Nothing consumes the provenance.~~ `/api/status.version.data` and the
  Health heading read the manifests (2026-09-16). Still worth a CI check
  that fails when the alias file is older than the newest set in the
  oracle bulk.
- **The lazy artifacts are still unmodelled**: printings (7-day TTL),
  gameplans (decklist hash), AI decks (kept forever), the engine H2 DB
  (image build). They don't belong in the build step, but they have no
  eviction, no size bound and no provenance either. Decide whether they
  want the same manifest treatment or an explicit "these are caches" rule.
- **Curated card-name tables still live in source**: `brackets.py`
  (mass land denial, extra turns), `deck_gen.py` (`FAST_MANA`),
  `precons.py` (`KNOWN_COMMANDERS`). Same class of checked-in card data as
  the alias file was, much smaller, and each is a judgement call rather
  than a pure derivation — so they may be *correct* as source. Worth a
  decision either way rather than drift.
