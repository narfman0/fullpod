# Headless client: small follow-ups (`docs/api.md`)

- `make smoke` runs on CI's own runner, on the engine built at the pin,
  whenever `engine/**` or the e2e scripts change and nightly
  (`.github/workflows/browser-checks.yml`, `docs/deploy-fly.md` §12) —
  and against the box after every promotion (§9).
- Golden-deck validation in bulk = `client.play()` per deck with
  `PLAY_LANDS` plus a "cast the commander when offered" policy.
