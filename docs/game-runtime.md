# Game runtime — design (as built, 2026-09-15)

How a game is created, seated, kept hot, kept alive and torn down. Server
code: `routes/games.py`, `services.py`, `game_config.py`, `xmage_launch.py` (engine + warm pool),
`xmage_game.py` (driver), `features.py`, `sweep.py`; client:
`NewGame.tsx`, `GameView.tsx`.

## Creating a game

`NewGame.tsx` is a sheet reachable from any lobby tab: Mode → Your deck
(your decks / a precon / random) → Opponents (1–3 AI seats; each random
precon / bracket 1–5 / a specific precon / a generated deck; ✦ marks a
bracket with no deck yet, which generates on start) → Start. Lobby
"Play", "Quick game", AI-deck rows and precon "vs it / Play it" open the
wizard pre-filled. Seats default to a random precon.

`POST /api/games {seat, opponents[], player_name}` (flat legacy params are
aliases; `normalize_game_config` produces one shape). The driver seats
1–3 AIs with per-seat engine usernames, decks, gameplans (generated in
parallel), pilots and log tails; seat ids are `AI-1..3`; the observer's
players list carries all seats; `game.created.format` says "Commander (N
players)". Multi-human tables are in `multiplayer-pods.md`.

## Always-hot engine

One XMage server JVM per box, started in the background at boot so uvicorn
listens in ~2 s (Fly's proxy 502'd cold wakes while the JVM booted).
`xmage_launch.WarmPool` pre-starts and replaces in the background:

- one **observer** in keepAlive mode (table created by a JSON line on
  stdin; readiness + table id via its health server);
- one **human bridge** in keepAlive mode (`join_table` MCP call);
- `FULLPOD_WARM_AI_BRIDGES` (default 2) keepAlive bridges for pilots — the
  pilot attaches with `--bridge-url` (fork: `connect_bridge_http`) and
  calls `join_table` itself.

Pilot bridge JVMs launch from a cached classpath (keyed by engine version)
instead of `mvn exec:java`. One shared **Xvfb** per server (`DISPLAY`
exported to children) replaces `xvfb-run` per JVM, which leaked an X server
on every kill. Ports come from a per-pool cursor (concurrent `free_port`
calls handed the human's port to an AI seat once). The image-build
prewarm boots the engine without the pool (`XMageServer(pool=False)`).

Measured on the dev box: table 0.7 s → pilot attached+joined 1.5 s →
engine match start ~3.4 s → first decision **6–8 s** (was 21–24 s). The
engine's own start is the floor; below ~6 s means XMage-side work. A
gameplan cache miss adds 30–60 s (Sonnet). Pool size 1 means two games
started within ~15 s make the second wait for a fresh spawn (~13 s).
On Fly (shared-cpu, iad): first HTTP 200 in 5 s after a cold wake, engine
+ pool ready ≈ 60 s; engine boot is ~4× slower than the dev box.

## Status, health, features

- `GET /healthz` — liveness only (200 unless the engine is `down`).
- `GET /api/status` — `{features:{llm, auth, maintenance, open_signin}, engine:
  ready|warming|down|off, games_running}`. Public (no auth).
- Game creation on a not-yet-ready engine is **held** (`_await_engine`, up
  to 150 s) rather than bounced; the wizard/table show "Warming up… starts
  automatically". 503 only when down or far too slow.
- `features.py`: LLM features are on exactly when `ANTHROPIC_API_KEY` is
  configured (env, or `engine/mage-bench/.env` on a dev box; set it to ""
  to force off). Without a key every opponent is coerced to the
  CPU pilot, `POST /api/ai-decks` and on-the-fly bracket generation return
  503, no budget checks, no warm AI bridges, no "(CPU)" suffix, and the
  Anthropic key is not needed to boot or play. The client hides the pilot
  toggle, ✦ hints, the usage pill and the generator; a "Warming up the
  engine…" pill polls `/api/status`.
- Owner-toggled feature flags (`flags.py`, Admin page): `maintenance`
  pauses new games; `open_signin` is in `soft-launch-auth.md`.

## Plans: free = XMage AI, pro = LLM within budgets

Per-account `plan` (`free` | `pro`; owner always pro; new accounts free).
Free: LLM seats, deck generation and table "+ LLM seat" → 403; CPU games
unlimited. Pro: LLM allowed within the per-user budgets
(`cost-and-usage.md`). `/api/me` reports `plan` + `llm_allowed`; the client
shows the LLM option **greyed with a lock** rather than hidden, plus a plan
note on the AI tab. The owner flips plans on the Admin page
(`POST /api/admin/users/{id}/plan`).

## Decisions in play

- **Smart stops** (Arena-style, default): the human is asked only at main
  phases, declare attackers/blockers, end of turn and when the stack is
  non-empty; "full control" asks at every window. Empty priority windows
  (nothing castable) are auto-passed server-side
  (`is_empty_priority_window`) while still refreshing the board.
- **Blockers are engine-verified**: the callback does not carry per-blocker
  legal attackers, so the driver diffs the requested `blk:` pairs against
  the `combat` groups in the next result and posts "X can't block Y — the
  engine left it unassigned" for any pair XMage dropped. The fork also
  exposes `can_block` per blocker choice, and the client lights only legal
  pairings.
- **Mana colour auto-pick** (fork, `ManaColorChooser`): the engine already
  auto-taps; the only prompt was a two-colour cost payable by an any-colour
  source (Command Tower + `{U}{B}`), where the wrong pick strands a pip.
  The chooser answers with the needed colour the other untapped sources
  can't produce, else any needed colour; other prompts are untouched.
- **Undo**: fork MCP tool `rollback_turns(turns)` → `PlayerAction.
  ROLLBACK_TURNS`; every bridge auto-grants `ADD_PERMISSION_TO_ROLLBACK_
  TURN` (CPU seats are never asked). Websocket `{type:"undo", turns}`
  answers the caller's pending decision with `__undo__:N`; the driver calls
  the tool, waits 1.5 s and resyncs via `get_action_choices`. Client: "↶
  Undo" in the game header (tap = start of this turn; long-press = previous
  turn), enabled while the game waits on you. XMage only honours it while
  you hold priority.

## Lifecycle

- `POST /api/games/{id}/pause` parks a resumable game (Pause in the game
  header); `DELETE /api/games/{id}` aborts: cancels the driver, kills observer,
  pilots and bridges (process groups). The client's Leave button calls it;
  app shutdown aborts all games; a dev restart refuses while
  `games_running > 0`.
- **Disconnect grace** (`FULLPOD_DISCONNECT_GRACE_S`, 90 s): at a table a
  dropped seat's decisions get the safe default until it reconnects.
  **Solo games pause** instead (phones background the browser constantly)
  and after `FULLPOD_ABANDON_SOLO_S` (60 min) are **parked** if resumable
  (`docs/save-resume.md`: processes stop, the record stays, History shows
  Resume) or aborted if not. Caveat on Fly:
  a paused game holds no connection, and `auto_stop_machines = "stop"`
  with `min_machines_running = 0` stops the machine within minutes of
  zero traffic — the game dies with it (seen 2026-09-16: phone slept,
  machine autostopped, phone woke into a fresh process). `suspend` is
  discouraged above 2 GB, so it's `min_machines_running = 1` or a
  keepalive through the proxy while games run — open in `TODO.md`.
- **Refusals carry a close code the browser can see**: the socket is
  accepted first and then closed with 4004 / 4401 / 4403. A close before
  accept is an HTTP 403 handshake rejection, which a browser reports as a
  bare 1006 — the client took that for a dropped network and retried a
  game the server no longer had, forever. The client also treats 4401 as
  final and, after two drops in a row, asks `GET /api/games/{id}` whether
  the game still exists before retrying more.
- **Leaving ends the game on the engine too** (2026-09-16): abort and
  pause first send the warm observer `{"command":"end_table"}`
  (`WarmObserver.end_table`), which removes the table it created —
  `TableManager.removeTable` → `game.end()`. Before this, killing our
  processes left the match running with its CPU players playing each
  other on the shared JVM: an abandoned game ran eleven minutes of "AI
  player thinks too long" and stalled a live game's bridge (report
  `f4c67e2c56`). Cold-spawned observers have no stdin loop, so a cold
  game still leaks until the next engine restart — the warm path is every
  game on the dev box.
- **The bridge's own messages reach the board**: "[System] …" lines the
  bridge attaches to a result as `recent_chat` — "Couldn't pay for
  Return of the Wildspeaker — {4}{G} still owed: not enough mana" when the
  auto-payer cancels a cast — are relayed to that seat as engine messages
  (`_relay_chat`). Before this a cast that died for mana vanished without
  a word and the card was hidden for the rest of the turn (report
  `642a561a1a`).
- **Abandoned tables**: when every human seat has been gone for
  `FULLPOD_ABANDON_S` (600 s) the game is aborted ("Abandoned — everyone
  left the table") so a closed tab can't leave pilots spending.
- **Orphan sweep** (`sweep.py`) at startup kills stale `ObserverMain` /
  `magebench.pilot` / `BridgeClient` processes from a crashed server.
- Engine "Card not found" at seating fails the game in ~2 s with the card
  named (`decks.md`).

## Connection honesty (client)

The badge shows the real state — "● live / ↻ reconnecting… / ○ offline"
with tooltips — not the raw websocket state. A 15 s heartbeat catches
silently dead mobile sockets; returning to the tab reconnects at once;
a server that no longer has the game (close code 4004) shows "The server
no longer has this game — Back to lobby" instead of retrying forever.
Rejoin / resume-on-reload work through the same path.
