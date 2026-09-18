# Card data ships as its own image, `ghcr.io/narfman0/fullpod-oracle:latest`, so a deploy never calls Scryfall

Every Scryfall fetch in the image build — the oracle bulk (`oracle` stage)
and the two API-derived seeds, flavor names and token art (`scryfall-seeds`
stage, 2026-09-18) — sits behind `ORACLE_REFRESH` today. That stops the
per-deploy fetching, but the fetch still lives *in the deploy*: when Depot
evicts one of those layers (it did on 2026-09-18, run 35366083715) or the
owner bumps the key, a promotion walks Scryfall from a shared builder IP and
a single 429 fails it. Owner decision (2026-09-18): card data is an artifact
with its own lifecycle, built and published separately; the deploy consumes
whatever `latest` is and cannot fail on Scryfall.

## The data image

`Dockerfile.oracle` in this repo builds `ghcr.io/narfman0/fullpod-oracle`
— the current `oracle` and `scryfall-seeds` stages moved out, nothing new:

- `/oracle/default-cards.jsonl` — Scryfall's `default_cards` bulk (~450 MB;
  kept gzipped if that is simpler, the card index reads either). Not
  `oracle_cards`: `todo/printings-offline.md` moves the card index onto
  `default_cards` so it can carry every printing and the running box stops
  calling Scryfall's API at all. One dataset feeds everything.
- `/seed/flavor-names.json`, `/seed/token-art.json` and their `.meta.json`
  — from `preprocess flavor-names` / `token-art`, run the way the
  `scryfall-seeds` stage runs them: the six stdlib generator modules
  copied in, no venv.
- Tags: `:latest` (what deploys consume) and `:YYYY-MM-DD` (pin or roll
  back if a bad one lands).

**Public.** `FROM` a public image is zero-config on Depot and podman alike,
and everything in it is free data (oracle text, token names + Scryfall URIs)
except `flavor-names.json`, the 55 KB trademark-name compilation
`docs/derived-data.md` keeps out of the repo. Owner call: public is
preferred; record the reasoning next to the existing one in `derived-data.md`
(generated and published is still not committed and still not curated).

**The card index stays in fullpod's Dockerfile.** `cards.sqlite3` is keyed
on the server's `SCHEMA_VERSION` — code-dependent (and with
`printings-offline.md` it carries the printings table and picks each
card's default art) — so it is built where the code is, bind-mounting the
bulk from the data image as it bind-mounts the `oracle` stage today. The data image is code-independent: if the
seed file formats ever change (`"version": 1` in both), bump the generator,
publish the data image first, then the server.

## Building it: `.github/workflows/oracle.yml`

`schedule` weekly (Scryfall republishes daily; sets land about monthly)
plus `workflow_dispatch`. Builds `Dockerfile.oracle`, pushes `:latest` and
the date tag with the built-in `GITHUB_TOKEN` (`packages: write`). A 429
fails *this* run and nothing else: a red badge, and `latest` stays at the
last good build. Retry-with-backoff on 429/5xx belongs here now
(`Retry-After` if given, else 1-2-4-8 s, ~5 tries, logged), together with
Scryfall's 50–100 ms courtesy delay between pages — the deleted
`todo/image-build-scryfall-429.md` in its right home.

By hand, from podman: `make oracle-push` — same Dockerfile, same tags,
`podman login ghcr.io` once. Both producers, one consumer.

**Derive from one bulk file, not the search API.** Today a cold build
makes ~24 Scryfall requests: 2 for the oracle bulk (fine — CDN, not
rate-limited) and ~22 paged `/cards/search` calls for flavor names (~4)
and token art (~18, 3113 prints at 175 a page), back-to-back with no
delay — the surface the 429s hit. Everything those pages return is also
in `default_cards`, so the data image downloads instead: `GET /bulk-data`
(1) + the `default_cards` file (1) = **two deterministic CDN requests, no
paging, nothing rate-limited**, and the card index, the printings, the
token art and the flavor names all derive from that one file.

English only (owner, 2026-09-18): `default_cards` carries every printing
in English (or the printed language when a card exists in only one), and
that is the product's scope now. The 29 flavor-name aliases that exist
only on non-English printings ("Godzilla, König der Monster";
`preprocess.py`'s `include:multilingual` note) are dropped by decision —
`all_cards` (2 GB, every language) was the only way to keep them and is
not worth it. Retire that comment and `flavor_cards_from_api`;
`flavor_cards_from_bulk` (already there; its "prefer the API" docstring
was about a stale *vendored* dump, not the bulk path) becomes the only
path. Token art needs the mirror, `token_prints_from_bulk(path)`: stream
the JSONL, keep `layout in {token, double_faced_token}`, run the existing
`_compact`, sort by `(released_at, set, collector_number)` so the oldest
print stays the deterministic default. Test: a fixture bulk yields the
expected `signatures`. Record the dataset's `updated_at` as
`source_modified` in each `.meta.json` (Scryfall regenerates every ~12 h,
so "unchanged since last week" is never true — provenance, not a skip
condition); keep every output sorted so a rebuild with no relevant change
is byte-identical and nothing downstream rebuilds for nothing. The retry
above then guards two requests instead of twenty-four.

## Consuming it: fullpod's `Dockerfile`

```dockerfile
FROM ghcr.io/narfman0/fullpod-oracle:latest AS oracle
…
COPY --from=oracle /seed/ /opt/fullpod/seed/
RUN --mount=type=bind,from=oracle,source=/oracle,target=/oracle \
    … preprocess card-index --oracle /oracle/default-cards.jsonl …
```

`ORACLE_REFRESH`, the download heredoc and the `scryfall-seeds` stage go
away, and with them `deploy.sh --refresh-cards` and the Makefile's
`ORACLE_REFRESH` knob (refreshing is now "run the oracle workflow"). BuildKit
(Depot) re-resolves `FROM …:latest` against the registry at every build, so
a new data image is picked up on the next promotion and busts only the two
layers that read from it (the seed `COPY`, the card index; about a minute).
Podman does not: `make image` passes `--pull=newer`.

## Health, treated differently

- The oracle workflow failing is the "data pipeline broke" signal; it must
  not touch `deploy-dev.yml`.
- The app already shows the data's age: `/api/status.version.data` carries
  each artifact's `built_at` and `source_modified`, and Admin Health's "Now"
  heading prints "oracle bulk <date>". With this change `built_at` becomes
  meaningful again (the data image's build time, not the last deploy). Add a
  soft warning there when the newest artifact is older than ~30 days — the
  staleness check `todo/derived-data-open.md` wanted for the alias file,
  and what makes a silently red workflow visible from the product.
- Reproducibility is deliberately traded away: the same SHA deployed twice
  can ship different card data. If that ever matters, an `oracle.pin`
  holding a digest is the same mechanism as `engine/mage.pin` — one file,
  nothing else changes. Not now.

## Docs to update when this lands

`docs/deploy-fly.md` §5c (the `ORACLE_REFRESH` row and the "every Scryfall
fetch is behind ORACLE_REFRESH" rule become "card data is
`fullpod-oracle:latest`"; also name Depot — the docs still say "Fly's remote
builder"), `docs/derived-data.md` (seeded artifacts: where each is built),
`Dockerfile` header comment, `Makefile`, `deploy.sh`. `todo/oracle-bulk-
follows-engine-pin.md` item 1 is mostly moot afterwards — a weekly `latest`
is always ahead of the engine — but items 2–3 (prove coverage, surface it)
stand; trim that file rather than delete it.

Superseded on landing: the `scryfall-seeds` stage (2026-09-18), which was
the right first step and is a 40-line removal.
