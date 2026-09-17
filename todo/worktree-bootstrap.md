# Worktrees: make a fresh one runnable in one command

A new worktree (`.claude/worktrees/<name>`, `docs/multi-agent.md`) has no
`server/.venv`, no `web/node_modules`, no `web/dist` and no engine
checkout, and two servers on one box must not share `~/.fullpod`. The
recipe that worked by hand on 2026-09-17 (first worktree server):

- own `FULLPOD_HOME` with `engine/seat/db` copied in from `~/.fullpod`
  (else the JVM rebuilds the card DB);
- `FULLPOD_CARD_DB` / `FULLPOD_XMAGE_CARDS` (and `FULLPOD_ORACLE_JSONL`)
  pointed at `~/.fullpod`'s, read-only;
- `FULLPOD_MAGE_ROOT` at the main checkout's built `engine/mage`
  (shared read-only; the pin is read from beside it, so provenance names
  the engine that is actually running); `~/.m2-fullpod-engine` shared;
- `PORT=8585` (any free one);
- `open_signin` set through `FlagStore` in the new home.

Make it `make bootstrap` (idempotent): `uv sync`, `npm ci`, `npm run
build`, the links, and write `.worktree.env` with the values above (port
from a stable hash of the worktree name); `make server` / `make smoke` /
`make test` read that file when present. Then a `SessionStart` hook in
`.claude/settings.json` runs it when the cwd is under `.claude/worktrees/`
and prints the port into the session's context. Do
`scope-orphan-sweep-to-own-home.md` first — until then a second server
kills the first one's engine on startup.

Not for a worktree: an engine change. That takes its own `engine/mage`
clone and build (one engine task at a time; the pin is the one cross-repo
coupling), never the shared link.
