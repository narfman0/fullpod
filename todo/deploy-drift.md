# Deploy drift: what the green checkmark doesn't prove

The CD path works (`docs/deploy-fly.md` §7) but a few things can drift
without anything going red. Landed 2026-09-16 (`docs/deploy-fly.md` §8–9): the image carries its
commit and `/api/status.version` reports it with the engine pin and each
seeded artifact's manifest; a promotion plays a CPU smoke game against the
box; `setup-flyctl` is pinned. What can still drift:

- **A by-hand `deploy.sh dev` ships the working tree, not a commit.**
  The dirty-tree prompt is the only guard and `-y` skips it (CI passes
  `-y`, correctly — its checkout is clean). Now that promotion exists,
  by-hand deploys should be the exception; stamping the SHA makes an
  unreproducible box visible instead of silent.
- **Card data only refreshes by hand.** The oracle bulk is a cached image
  layer, re-fetched only when `ORACLE_REFRESH` is bumped (§5c); its age is
  now legible (`/api/status.version.data.cards.built_at`, the Health
  heading) but nothing refreshes it. A monthly scheduled
  `deploy.sh dev --refresh-cards` would; it can share the cron below.
- **No cold build ever happens.** Fly builds on a Depot builder whose
  layer cache is shared with by-hand deploys — the first promotion
  reused 31 layers and did ~4 s of real work. That's the upside; the
  downside is that nothing proves the image still builds from zero, so
  rot in the engine clone/patch stage would only surface when the cache
  is evicted, at the worst possible moment. A monthly cache-busting
  build (no deploy) would keep it honest.
