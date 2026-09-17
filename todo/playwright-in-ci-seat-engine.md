# Playwright checks in CI on the seat engine

The local Playwright recipe works on the new engine; CI does not run it
(`ci.yml` deliberately builds no engine). Now that the engine is one JVM
built from `engine/mage.pin` (`docs/engine.md`), decide whether a CI job
can build it (the fork's own CI already does, `docs/rearch.md` §9) and
run the browser checks against a real server — or keep them a by-hand
gate on pin bumps. Related: `make smoke` is only run after a promotion,
not on CI's own runner, so a pin bump is proven late
(`followups-headless-client.md`).
