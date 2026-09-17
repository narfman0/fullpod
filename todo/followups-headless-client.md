# Headless client: small follow-ups (`docs/api.md`)

- `make smoke` runs against the box after every promotion
  (`docs/deploy-fly.md` §9) but not on CI's own runner (no engine image),
  so an engine pin bump is only proven once it is promoted — run it by
  hand before, on pin bumps (see `playwright-in-ci-seat-engine.md`).
- Golden-deck validation in bulk = `client.play()` per deck with
  `PLAY_LANDS` plus a "cast the commander when offered" policy.
