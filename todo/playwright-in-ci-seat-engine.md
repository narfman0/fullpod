# Playwright checks in CI on the seat engine

The local Playwright recipe works on the new engine; CI does not run it
(`ci.yml` deliberately builds no engine). Now that the engine is one JVM
built from `engine/mage.pin` (`docs/engine.md`), decide whether a CI job
can build it (the fork's own CI already does, `docs/rearch.md` §9) and
run the browser checks against a real server — or keep them a by-hand
gate on pin bumps. Related: `make smoke` is only run after a promotion,
not on CI's own runner, so a pin bump is proven late
(`followups-headless-client.md`).

The first browser check exists: `server/tests/e2e/skip_in_browser.py`
(Playwright 1.58 Firefox, a server-dev dependency; a spawned server with
`FULLPOD_IDLE_SEAT_S=2`, two accounts, eight assertions, ~40 s, no API
key). It is the shape a CI job would run; what it needs is the built
engine and `web/dist`, which is the whole question above.

