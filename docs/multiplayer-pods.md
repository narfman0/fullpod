# Friends & multiplayer pods — design (2026-09-15)

Starting point (2026-09-15): one human seat (`HUMAN_SEAT = "You"`), N
AI/CPU seats, one `_human_loop`, one `DecisionRouter` keyed by seat, one
websocket that streams the whole game to whoever connects. The engine runs
Commander Free-for-All with any number of seats already. Multiplayer is
mostly server plumbing plus per-seat privacy. As built today, a human
seat is a `SeatPlayer` in the engine (`engine.md`) and every seat drives
its own `next_decision` / `choose_action` loop over the game's one
socket; a two-human pod starts in 0.0 s and reaches turn 3 in 0.7 s.

## Identity for tables

Tables need to know who is who across phones: the auth session
(`Identity {user_id, name}`). (The original design also had an anonymous
per-browser cookie for an auth-off LAN mode; both were removed 2026-09-15 —
sign-in is always on.)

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
- `POST /api/tables/{code}/rules {free_mulligans, starting_player}` (host,
  while open; `game-runtime.md` "Table rules") — the view carries `rules`.
- `POST /api/tables/{code}/start` (owner; all humans ready) → builds the
  game config: humans in seat order, AI/CPU seats, creates the game with
  `humans=[{seat, user_id, name, dck}]`, sets `status: playing`.
- `WS /ws/tables/{id}` pushes table changes to everyone on the join page.
- Share: the join page is `/#/t/<code>`; QR code rendered client-side.

## Driver changes (`xmage_game.py`; the loop is `seat_loop.py` since 2026-09-17)

- A `HumanSeat(seat, user, dck, label)` list instead of one; every human
  is a seat in the engine's `create_game`.
- One `human_loop(game, seat)` task per human; each calls `router.ask(seat, …)`
  and drives its own `next_decision` / `choose_action` loop.
- `board.state` was one seat's view (its hand visible). Emit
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
- A seat knocked out (dead, or conceded — `POST …/concede`) while others
  play on stays in the session as a watcher (`seat.out`, boards from
  `state`); the game ends when the engine's does, not when the first
  person is out (`game-runtime.md` "Leaving and conceding", 2026-09-17).
- Undo asks the table (2026-09-18): with another person still in, ↶ is a
  request — every other human gets "X wants to undo to the start of this
  turn — allow it?" as a confirm laid over whatever they were asked; all
  must allow, the first deny cancels it and the log says who (`game-runtime.md`
  "Undo"). A seat that is skipped or dropped is answered Deny — the
  question's own default, never its first option — so a host can't spend
  a guest's veto for them (#123).

## Client

- `GameView` gets `mySeat` from `/api/me`-or-anon + `game.created.seats`;
  the ring rotates so the caller is at the bottom; AI/CPU/human labels.
- Table screen: code, QR, seat list with ready toggles, deck picker
  (reuses the wizard's seat picker), Start for the owner.
- Lobby Play tab: "Host a table" / "Join with code" next to New game.

## Cost and limits

3 Haiku pilots at a 4-seat table ≈ 3× the per-decision spend; CPU seats
are free — default AI fill to CPU for pods, LLM by choice. Engine memory
per table is a few tens of MB regardless of seats.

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
join page over `/ws/tables/{code}`. The driver runs one `_human_loop`
per human seat (`HumanSeat`; seats "You", "P2"…), per-seat
smart stops, and `board.state` carries `seat`. The game websocket tells
the client its seat, forwards other humans' boards with hands stripped,
turns their decisions into `decision.waiting` markers ("Waiting for
Bob…"), and only accepts answers for the caller's seat. Identity = the
account. Disconnect
grace (`FULLPOD_DISCONNECT_GRACE_S`, 90 s) auto-passes a dropped seat;
abandonment rules are in `game-runtime.md`. Replays offer a point of view
per seat. Verified with two headless browsers + a CPU seat: each saw its
own hand, decisions routed per seat. Spectators: "Spectators by code"
below and `spectate.md`. Open: hosted play.

## Visibility: public or private, per game (2026-09-17)

Owner request: the owner's History showed every game on the box — friends'
games, the two CI games after each dev deploy — and anyone holding a table
code could watch a game meant for four friends. Every game and table now
carries `visibility: public | private`, chosen when it is made and changed
by the host at any time.

- **Private** means the game is not in anyone's listing but its
  participants' (creator, seated humans, and the owner), and nobody else
  can read it: `GET /api/games/{id}`, `/events`, `/board`, the socket
  and `POST /api/tables/{code}/watch` all answer as if it did not exist
  (`404`; watch is `403`). The code still seats invited players — a
  private table is still a table with a QR — it just admits no watchers
  once the game is on. The replay follows the same rule.
- **Public** means any signed-in account may read it: open it, replay
  it, watch it by code with hands stripped. Reading is not touching:
  pause, leave, skip and the visibility itself stay with the
  participants (`may_touch`) and the host (`is_host`). Before this
  change a spectator the code admitted could pause or leave the game;
  `may_touch` no longer includes spectators.
- **Defaults.** Tables are private — a code is an invitation, not an
  announcement. Solo games against AI are public — nothing to hide, and a
  replay is the thing worth showing someone. A record from before the
  field existed is private (strangers never saw it).
- **Where it lives.** On the table document (`tables.visibility`), on
  `game.created` (`data.visibility`) so the record carries it, and on a
  `game.visibility` event whenever the host changes it (the last one
  wins; a stopped game's at most 12 times an hour, `share-replays.md`
  "What a read costs"). `Game.visibility` mirrors the record in memory; a resume reads
  it back; `history.summarize_game` reports it per row; going private
  clears `game.spectators` and closes their sockets (`4403`). A change on
  a playing table's game updates the table and the other way round, so
  the two never disagree.
- **Listings.** `GET /api/games` is now *your* games for everyone,
  the owner included: created or sat at (`history.is_participant`). The
  box-wide view the owner used to get by default is `?all=1`, offered as
  "Everyone's games (owner view)" on History. A public game is what
  `share-replays.md`'s public histories and People tab list; this flag
  is what they filter on.
- **Client.** The wizard's last step has Public / Private (solo games
  default public); the table page shows the badge and gives the host
  "make public" / "make private"; the board header gives the host the
  same toggle while the game runs; History rows carry a `private` badge.
- **CI.** `client.py smoke --private` and `pod --private` create private
  games; `deploy-dev.yml` passes both. The smoke used to run as the
  *owner's* access token, which is why "Smoke" games sat in the owner's
  History. Since 2026-09-17 both repo secrets are friend accounts made for
  CI on dev and nothing else: `FULLPOD_SMOKE_TOKEN` is `ci@fullpod.local`
  (token "deploy-dev smoke"), `FULLPOD_SMOKE_GUEST_TOKEN` is
  `ci-guest@fullpod.local` ("ci-pod-guest"); the owner's old "ci-smoke"
  token is revoked. Both are `friend`, no LLM, so CI can only ever play
  CPU seats. Rotating one: sign in as the account (open sign-in is on for
  dev), mint a token in the Account sheet or `POST /api/auth/tokens`, `gh
  secret set`, revoke the old one.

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
- **Seating is instant.** (With the previous engine a JVM per guest had
  to be warmed as people joined; today every seat is a player object in
  the one engine, seated by the `create_game` call.) The driver still
  announces "Bob seated" so the start is legible.
- **A present-but-idle player.** After `FULLPOD_IDLE_SEAT_S` (five
  minutes by default — a safe threshold, owner decision 2026-09-17; it
  was 60 s) of an unanswered `decision.waiting` the others see "Bob is
  taking a while"; the host (seat "You", or the owner) gets **Skip** →
  `POST /api/games/{id}/skip {seat}`, which answers that seat's pending
  decisions with the safe default — the same path the disconnect grace
  uses — and says so on the stream. The threshold is the server's check
  too, not only the client's (#123): the router remembers when each
  question was asked, Skip answers only the ones older than
  `FULLPOD_IDLE_SEAT_S`, and a seat with nothing that old pending is 409 —
  before this a host could answer a guest's blockers the moment they were
  asked. The disconnect grace has no such check: a dropped seat is
  answered for as soon as its grace is up. The idle player's own tab flashes
  "Your turn" in its title and the phone buzzes (`navigator.vibrate`)
  three quarters of the way there. The socket's hello carries the
  threshold, so the client and the server agree without a build. Watched
  in a real browser by `server/tests/e2e/skip_in_browser.py`
  (Playwright Firefox against a spawned server with the threshold at 2 s:
  the marker appears, only the host sees Skip, pressing it answers the
  seat's decision and the stream says who did it).
- **Spectators by code.** After the start the code still answers: `POST
  /api/tables/{code}/watch` adds the caller to `game.spectators`,
  `may_see` admits them, and the game websocket already gives a
  seat-less viewer the hand-stripped view. The table page does this for
  anyone who opens the link late instead of bouncing them — on a public
  table; a private one refuses ("Visibility" below). A spectator reads the
  table's chat and never writes to it (`game-runtime.md` "Player chat");
  going private takes the chat away with the socket, like everything else.
- **Invite by email.** The host's table page has an invite field → `POST
  /api/tables/{code}/invite {email}` sends a magic link carrying
  `next: "#t/CODE"`, so the friend lands on the table after signing in
  (and has an account from then on, like any sign-up).
- **Phone layout at four seats** (390 × 844, three CPU opponents): no
  horizontal overflow, all four tiles render; the three opponent tiles
  take about half the height because long commander names wrap in the
  ring. Usable; a compact ring tile (one-line name, ellipsis) is the
  improvement, noted in the TODO.

Still to do by hand: a real game on dev with a friend's phone through
the QR — the headless pod proves the server and the sockets, not the
phone's browser.

## Invite and join without a code (2026-10-04, #64)

Until this a person reached a table only out of band — the code read out,
the link, the QR, an email address. The People tab already knew who you
follow and who you have played with (`share-replays.md`); now tables use it.

- **The host invites people they know.** The table page lists who the
  host follows, then who they have played with, as buttons: one press
  invites (`POST /api/tables/{code}/invite/{user_id}`), a second
  withdraws (`DELETE`). The invitation is a row on the table document
  (`invited: [{person, name}]`); no mail is sent and no address is read.
  The view's `invited` is the host's own list — nobody else at the table
  learns who was asked — and drops whoever has sat down.
- **The Play tab lists tables you may join.** `GET /api/tables` carries
  `joinable` beside `tables`: open tables with a seat free that you do
  not sit at, where the host invited you, follows you, or has played
  with you (the last hundred games). Invitations sort first and carry
  "invited you". **Join** is the same `POST …/join` the code uses.
- **The relation is the host's** (owner decision, 2026-10-04). Following
  is one-way with no approval and tables are private by default — "a
  code is an invitation, not an announcement" — so a table listed to
  whoever follows its host would let a stranger find a private table by
  following. It is listed only to people the host chose (followed,
  invited) or sat down with. Having played together is the same fact
  from either seat, which is why the route answers it from the caller's
  own games for every host at once.
- **Not a gate.** The code still seats anyone who has it; this only
  decides what is *listed*. Visibility (who may watch) is unchanged.
- **Limits.** The lobby learns of a new table on its next refresh — no
  push, no presence, no notification. An invitation to a table that
  fills or starts simply stops being listed.

## What one account may open and ask (2026-12-21, #132)

Every lobby load reads the tables it may join, so what one account adds
to that set is bounded, and a lobby reads only its own part of it:

- **A host holds at most three tables open** (`MAX_OPEN_TABLES`, open or
  starting; a fourth is `409`) and opens at most 20 an hour
  (`TABLES_PER_HOUR`, `429`). A playing table does not count: a paused
  game keeps its table. The owner is not capped.
- **An invitation is for someone the host knows**: the host follows the
  invitee or has played with them (the same people the table page
  offers), else `403`. A table asks at most 12 people
  (`MAX_INVITES_PER_TABLE`, `409`) and a host sends at most 30 invitations
  an hour (`INVITES_PER_HOUR`, `429`; asking someone already asked is
  free). Following needs no approval, so the cap, not the relation, is
  what bounds how many tables a stranger can put on one Play tab: three
  per host at a time.
- **The lobby's reads are filtered in the store.** A table document
  carries `people` (the seated accounts) and `invited_ids`, rewritten on
  every save; `GET /api/tables` asks for open tables whose `invited_ids`
  holds the caller, open tables hosted by people who follow the caller or
  played with them (one read of the caller's followers, the games they
  already read), and the tables the caller sits at — three filtered
  reads, in a thread. It used to list every open table on the box and ask
  the store about each host, on the event loop. Tables saved before the
  fields existed get them at boot (`backfill_ids`).
- **Closed tables are deleted** a week after they close, by the daily
  sweep (`prune_done`); nothing reads a closed table.
