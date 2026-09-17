# Friends & multiplayer pods — design (2026-09-15)

> **2026-09-16, one-JVM engine:** a human seat is a `SeatPlayer` in the
> engine, not a bridge JVM; every seat drives its own `next_decision` /
> `choose_action` loop over the game's one socket, so "a warm bridge per
> seat", `reserve_bridges` and the observer's players config are gone.
> A two-human pod starts in 0.0 s and reaches turn 3 in 0.7 s.

Today: one human seat (`HUMAN_SEAT = "You"`), N AI/CPU seats, one warm
human bridge, one `_human_loop`, one `DecisionRouter` keyed by seat, one
websocket that streams the whole game to whoever connects. The engine runs
Commander Free-for-All with any number of seats already. Multiplayer is
mostly server plumbing plus per-seat privacy.

## Identity for tables

Tables need to know who is who across phones: the auth session
(`Identity {user_id, name}`). (The original design also had an anonymous
per-browser cookie for an auth-off LAN mode; both were removed 2026-09-15 —
sign-in is always on, and the `open_signin` flag makes a LAN phone a
one-field sign-in.)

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
account. Disconnect
grace (`FULLPOD_DISCONNECT_GRACE_S`, 90 s) auto-passes a dropped seat;
abandonment rules are in `game-runtime.md`. Replays offer a point of view
per seat. Verified with two headless browsers + a CPU seat: each saw its
own hand, decisions routed per seat. Open: spectator link, hosted play.

## Towards end-to-end pods (2026-09-16)

An investigation (TODO "End-to-end multiplayer pods") found the pieces
above had only ever run on a LAN with two headless browsers — never three
or four humans, never a second human on `fullpod-dev`. What landed:

- **Tables finish.** `GameRegistry.on_game_over` (finished / crashed /
  aborted, not paused) closes the table its game was started from
  (`tables.finish_game`); the ops loop closes open tables untouched for
  six hours (`sweep_idle`). Before this every played table stayed
  "playing" in each seat-holder's lobby for ever.
- **A pod runner.** `client.py pod` — one token hosts, guest tokens
  (`--guest-token`, or `FULLPOD_GUEST_TOKENS`) join by the code, everyone
  picks a random precon and readies, the host starts, every seat plays
  its own websocket to turn N; distinct seats and no `error` events or
  it raises. Local runs: 2 humans, 2 humans + CPU, **4 humans** (seats
  P2–P4, turn 3 in 13 s). The deploy job runs the two-human variant
  against the box after the solo smoke (`FULLPOD_SMOKE_GUEST_TOKEN`, the
  `ci-guest` account), so a promotion proves a pod starts.
- **A warm bridge per seat.** `WarmPool.reserve_bridges(n)` is called as
  a table is created and each human joins, so the start doesn't pay a
  cold JVM boot per guest (the 4-human e2e still shows `pool.starved`
  ×3 because it joins and starts within 30 ms; real joins are minutes
  apart). The driver announces "Seating Bob…" / "Bob seated" so the
  wait is legible.
- **A present-but-idle player.** After 60 s of an unanswered
  `decision.waiting` the others see "Bob is taking a while"; the host
  (seat "You", or the owner) gets **Skip** → `POST
  /api/games/{id}/skip {seat}`, which answers that seat's pending
  decisions with the safe default — the same path the disconnect grace
  uses — and says so on the stream. The idle player's own tab flashes
  "Your turn" in its title and the phone buzzes (`navigator.vibrate`)
  after 45 s.
- **Spectators by code.** After the start the code still answers: `POST
  /api/tables/{code}/watch` adds the caller to `game.spectators`,
  `may_touch` admits them, and the game websocket already gives a
  seat-less viewer the hand-stripped view. The table page does this for
  anyone who opens the link late instead of bouncing them.
- **Invite by email.** The host's table page has an invite field → `POST
  /api/tables/{code}/invite {email}` adds the address to the allowlist and
  sends a magic link carrying `next: "#t/CODE"`, so the friend lands on
  the table after signing in — no Admin needed once open sign-in is off.
- **Phone layout at four seats** (390 × 844, three CPU opponents): no
  horizontal overflow, all four tiles render; the three opponent tiles
  take about half the height because long commander names wrap in the
  ring. Usable; a compact ring tile (one-line name, ellipsis) is the
  improvement, noted in the TODO.

Still to do by hand: a real game on dev with a friend's phone through
the QR — the headless pod proves the server and the sockets, not the
phone's browser.
