# Code health: what is still open

Landed 2026-09-16 (`docs/server-layout.md`): `create_app` split into
`services.py` / `deps.py` / `routes/*` with pydantic bodies for the
state-changing routes; `XmageGame._run` carved into seven named steps;
one `resolve_cpu` rule for AI seats; `api.ts` on four helpers; the
Scryfall attribution in the lobby footer. Still open:

- `routes/games.py` is the largest router (436 lines) because the game
  websocket and the creation path live together; if it grows, the
  websocket is its own module.
- The ops loop (`app.py`) is the last thing in `app.py` that isn't
  wiring; it becomes `ops.py` when it gains a fourth job.
- Tests exercise the driver only through the scripted stub; a
  driver-level test of `_assemble_seats` (decks, usernames, labels, hashes)
  with fakes for the pool would catch the seat-assembly regressions the
  smoke game only sees late.
