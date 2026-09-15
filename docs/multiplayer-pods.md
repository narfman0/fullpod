# Friends & multiplayer pods — design (2026-09-15)

Today: one human seat (`HUMAN_SEAT = "You"`), N AI/CPU seats, one warm
human bridge, one `_human_loop`, one `DecisionRouter` keyed by seat, one
websocket that streams the whole game to whoever connects. The engine runs
Commander Free-for-All with any number of seats already. Multiplayer is
mostly server plumbing plus per-seat privacy.

## Identity for tables

Tables need to know who is who across phones. Use the auth session from
the soft-launch design when it is on; when auth is off (LAN/Tailscale),
mint an **anonymous identity cookie** (`fp_anon = <id>.<hmac>`, display
name from the lobby field) so multiplayer on the LAN works before email
login exists. Both produce the same `Identity {user_id, name}` object for
the rest of the server.

## Table model and lifecycle

`Table {table_id, code (6 chars, unambiguous alphabet), owner, created,
format: "commander", seats: [{seat: "P1".."P4", kind: human|ai|cpu,
user_id?, name, deck?: {deck_id|precon_id|ai_deck_id|random}, ready}],
status: open|starting|playing|done, game_id?}` persisted at
`$FULLPOD_HOME/tables/<id>.json`, in-memory registry with a per-table
asyncio broadcast.

- `POST /api/tables {seats: 2..4, ai_fill: [...]}` → owner sits in P1.
- `GET /api/tables/{code}` → public view (names, readiness, no decks).
- `POST /api/tables/{code}/join` → next open human seat, or spectator.
- `POST /api/tables/{code}/seat {deck}`, `/ready`, `/leave`.
- `POST /api/tables/{code}/start` (owner; all humans ready) → builds the
  game config: humans in seat order, AI/CPU seats, creates the game with
  `humans=[{seat, user_id, name, dck}]`, sets `status: playing`.
- `WS /ws/tables/{id}` pushes table changes to everyone on the join page.
- Share: the join page is `/#/t/<code>`; QR code rendered client-side.

## Driver changes (`xmage_game.py`)

- `HumanSeat(seat, user, dck, label, warm_bridge)` list instead of one;
  `WarmPool.acquire_bridge()` once per human (pool `size` becomes the
  expected table size; spawn more on demand — a bridge is ~105 MB).
- One `_human_loop(seat)` task per human; each calls `router.ask(seat, …)`
  and drives its own bridge. The observer's `players` config lists every
  human as `type: "pilot"` with their bridge username, as today.
- `board.state` today is the human bridge's view (its hand visible). Emit
  one `board.state` **per human seat** (`seat=` field), and have the
  websocket forward `board.state`/`decision.requested` only for the
  caller's seat (plus a hand-less public snapshot for spectators).
  Everything else (engine messages, decision.taken labels, game.finished)
  is public.
- `DecisionRouter` already keys by seat; the websocket must map the caller
  → seat via the identity cookie and refuse answers for other seats.
- Smart stops per seat (`full_control` becomes per human).
- Disconnect handling: on websocket close, start a grace timer (env, 120 s);
  if the seat has a pending decision when it expires, answer the safe
  default (pass / no blocks) and keep doing so until the player reconnects
  (`?since=` resume already works). Show "waiting for <name>" to others.

## Client

- `GameView` gets `mySeat` from `/api/me`-or-anon + `game.created.seats`;
  the ring rotates so the caller is at the bottom; AI/CPU/human labels.
- Table screen: code, QR, seat list with ready toggles, deck picker
  (reuses the wizard's seat picker), Start for the owner.
- Lobby Play tab: "Host a table" / "Join with code" next to New game.

## Cost and limits

3 Haiku pilots at a 4-seat table ≈ 3× the per-decision spend; CPU seats
are free — default AI fill to CPU for pods, LLM by choice. Bridges/observer
memory per table is unchanged (one observer per game).

## Order

1. Identity primitive (anon cookie; auth cookie when on). 2. Tables +
   join code + table websocket (no game yet). 3. Multi-human driver +
   per-seat streams + websocket seat mapping (LAN: two phones + 1 CPU).
4. Disconnect grace + waiting states. 5. Hosted (needs deploy + auth).

## As built (2026-09-15)

`tables.py`. `POST /api/tables` (host); join by 6-char code or `#t/CODE`
link (the join page shows a QR code from `GET /api/tables/{code}/qr.svg`,
local SVG, using `FULLPOD_PUBLIC_URL` or the request host); seat / ready /
leave; the host adds XMage-AI or LLM seats, resizes 2–4, starts; live
join page over `/ws/tables/{code}`. The driver runs one warm bridge +
`_human_loop` per human seat (`HumanSeat`; seats "You", "P2"…), per-seat
smart stops, and `board.state` carries `seat`. The game websocket tells
the client its seat, forwards other humans' boards with hands stripped,
turns their decisions into `decision.waiting` markers ("Waiting for
Bob…"), and only accepts answers for the caller's seat. Identity = the
account when auth is on, else the per-browser anon cookie. Disconnect
grace (`FULLPOD_DISCONNECT_GRACE_S`, 90 s) auto-passes a dropped seat;
abandonment rules are in `game-runtime.md`. Replays offer a point of view
per seat. Verified with two headless browsers + a CPU seat: each saw its
own hand, decisions routed per seat. Open: spectator link, hosted play.
