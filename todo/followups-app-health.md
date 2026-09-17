# App health: small follow-ups (`docs/app-health.md`)

- A real pager (webhook / Sentry alert rule) once someone other than the
  owner depends on the box; today: the lobby banner and the daily digest.
- Engine-side pilot decision latency (requested → answered) — the pilot
  log only gives the LLM round trip.
- Reports could carry a client-side screenshot (needs a canvas library);
  the console tail and the replay-at-step landed 2026-09-16.
- Reports: History rows don't show a report's state (the Account sheet
  is the list); no "fresh capture" on reopen (the reporter's note is it).
- Health: count games alive on the engine vs games the app knows, alert
  on orphans (cold-path games still leak on abandon).
