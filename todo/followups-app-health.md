# App health: small follow-ups (`docs/app-health.md`)

- A real pager (webhook / Sentry alert rule) once someone other than the
  owner depends on the box; today: the lobby banner and the daily digest.
- Reports could carry a client-side screenshot (needs a canvas library);
  the console tail and the replay-at-step landed 2026-09-16.
- Reading a box's engine log (`$FULLPOD_HOME/engine/seat-host.log`, where
  the out-of-heap of report `fa5cec13dd` was found) is still
  `fly ssh sftp get /data/engine/seat-host.log -a fullpod-dev`; it wants a
  `client.py` subcommand (an owner-only tail endpoint, say) so it isn't an
  `fly ssh` recipe (AGENTS.md, 2026-09-18 decision). From
  the heap investigation (`docs/engine.md` "What a think holds"), 2026-09-24.
