# `client.py status`: one tested reader for what is live on a box

"Checking what is deployed" is the example the CLI-tools rule names
(AGENTS.md, owner 2026-09-18), and three callers now read `/api/status`
by hand: `deploy-dev.yml`'s live-games step (curl + jq for
`games_running` and `version.engine_pin`, `docs/deploy-fly.md` §10), the
`next` skill, and the owner in a terminal. A `fullpod_server.client
status [--json]` subcommand next to `reports` — fixed input, fixed
output, message text as a template, tested like the rest of
`client.py` — would give them one reader: games running, engine pin,
version/sha, card-data age, feature flags. Then the workflow step is
`uv run python -m fullpod_server.client status --json | jq …`, or better
an exit code the step reads. Small, and it removes the last hand-rolled
curl from CD.
