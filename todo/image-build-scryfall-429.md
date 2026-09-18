# Image build: retry Scryfall 429s instead of failing the promotion

The 2026-09-18 14:41 promotion (`deploy-dev` run 35357762021) failed in
the Fly remote builder at the `token-art` layer: the *first* request of
`fetch_token_prints` got `HTTP Error 429: Too Many Requests` and
`preprocess.py` / `token_art.py`'s `_fetch_json` has no retry, so the
whole image build died 0.2 s into that step. `gh run rerun --failed`
eight minutes later went through. Two Scryfall-paged steps run back to
back in the build (`flavor-names`, 4 calls; `token-art`, ~18 pages of
175) and the builder's egress IP is shared, so a 429 is a matter of
when, not if — and it costs a full engine + web rebuild queue slot and
the owner noticing.

## Fix

- One `_fetch_json` (they are copy-pasted between `preprocess.py` and
  `token_art.py`): on 429 or 5xx sleep `Retry-After` if given, else
  backoff 1, 2, 4, 8 s, up to ~5 tries, then raise. Log each retry so
  the build log says what happened. Scryfall asks for ≤10 req/s and a
  small courtesy delay between pages — honour that (50–100 ms between
  pages) rather than relying on retries alone.
- A test with a stub that 429s once then succeeds, and one that 429s
  forever and raises.

## Not this

Caching the artifacts across builds (a seed stage keyed on the
`.meta.json` date) would also remove the fetch from most builds, but
that is `todo/derived-data-open.md`'s question, not a retry.
