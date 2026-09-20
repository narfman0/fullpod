# Hold the box up while a game is live: a keepalive through the proxy, not the board's socket

## What happened (2026-09-19, fullpod-dev)

The owner was 38 turns into a 4-player free-practice game (id
`627477543b2b`, three XMage CPU seats) when the app got a shutdown
signal at 23:07:33 EDT. `shutdown_all` did its job — "Server update in
progress — this game ends here: Has an XMage-AI seat: its moves aren't
recorded, so the game can't be recreated." — and the game was gone. A
stale 0-turn game from a minute earlier (`5b30567d0412`) died with it.

No promotion was involved (last deploy v50 at 16:27). Fly keeps five
machine events and 100 log lines, so the 23:07 stop's initiator is not
on record, but the next stop is: at 23:20:15, six minutes after the
owner's last request, `proxy … App fullpod-dev has excess capacity,
autostopping machine`. Nothing else sends SIGINT to that box.

Fly stops the single machine whenever it sees zero connections
(`min_machines_running = 0`). The design assumed the board's websocket
keeps it alive (`docs/deploy-fly.md` "Idle → $0"). Two things say it
was not open at 23:07: a live board reconnects within 1.5 s and any
request restarts a stopped machine, yet the box stayed down for 38 s
(boot at 23:08:12). A phone screen going dark or a backgrounded tab —
the 2026-09-16 incident in `docs/game-runtime.md` — fits.

The 2026-09-16 decision (`todo/followups-game-runtime.md`: keep
`min_machines_running = 0`, resumable games survive the restart) does
not hold for the games being played in the Haiku-only test phase: a
free-practice game against XMage's CPU can never be resumed.

## The fix

The server holds a connection to its own public host while any game is
live — through the platform's proxy, so the proxy sees load and leaves
the machine alone — and drops it when the last game ends, so an idle
box still stops to $0. The browser is no longer what keeps the server
alive.

- A websocket route the app itself dials (`wss://<FULLPOD_PUBLIC_URL
  host>/ws/keepalive`), gated by a per-process secret so nobody else can
  hold the box up.
- The ops loop opens it when `running()` is non-empty and closes it when
  it is empty; a dropped connection is redialed with backoff while games
  run. Structured log lines say when it is held and released.
- On by itself when `FULLPOD_PUBLIC_URL` is an https URL (Fly); off for
  `make server` and tests; `FULLPOD_KEEPALIVE_URL` overrides.
- Tests: the loop's decisions against a fake dialer (open on the first
  live game, close on the last, redial after a drop), the route's gate.
- `docs/deploy-fly.md` "Idle → $0", `docs/game-runtime.md`'s caveat and
  `docs/configuration.md` say how it works; the 2026-09-16 bullet in
  `todo/followups-game-runtime.md` goes.

Not this: `auto_stop_machines = "suspend"` (Fly caps suspendable
machines at 2 GiB and falls back to stop; the box is 4 GB) and
`min_machines_running = 1` (about $25/month for the dev box, and idle
stops being free).
