# App health: small follow-ups (`docs/app-health.md`)

- A real pager (webhook / Sentry alert rule) once someone other than the
  owner depends on the box; today: the lobby banner and the daily digest.
- Reports could carry a client-side screenshot (needs a canvas library);
  the console tail and the replay-at-step landed 2026-09-16.

The rest landed 2026-09-19 (`docs/app-health.md`): the pilot log's decision
clock next to the LLM round trip, a report's state on its History row, and
the engine's own game count with an orphan alert.
