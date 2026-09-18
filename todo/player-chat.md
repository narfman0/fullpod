# Player chat: a text channel between the humans at a table, on by default, off per table, read-only for spectators

Owner (2026-09-18): "add a task for player chat. the lobby should make
this configurable (so it can be disabled) but enabled by default.
spectators should see the chat but not be able to participate."

## What exists

- Nothing player-to-player. The word "chat" in the code today is the
  *engine's* channel — `recent_chat` / `_relay_chat` carry XMage's
  "[System] …" lines to a seat as `engine.message`
  (`docs/game-runtime.md` "The engine's own messages reach the board").
  Don't reuse that name or path; it is the engine talking, not people.
- A per-table setting already has a home: `models.TableRules`
  (`free_mulligans`, `starting_player`), set by the host in the wizard's
  Opponents step and on the pod table via `TableRules.tsx` and
  `POST /api/tables/{code}/rules`, recorded on `game.created.rules` so
  every viewer and the replay know (`docs/game-runtime.md` "Table rules").
- Who is who is settled: `may_touch` (participants — seated humans, the
  creator, the owner) and `may_see` (participants, plus anyone signed in
  for a public game, plus `game.spectators` admitted by code) in
  `routes/games.py`; the game websocket's first message says which seat
  the caller is (`null` = spectator, `docs/api.md` "The game websocket").
- The stream is the product: everything visible hangs off the
  append-only event log (log, replay, undo). Chat is an event, not a
  side channel.

## What to build

1. **The setting.** `TableRules.chat: bool = True`. One more control in
   `TableRules.tsx` ("Chat: on / off"), next to mulligans and starting
   player, in both places the component already appears; guests see it
   read-only like the others. It travels the same road
   (`GameCreate.rules` / table record → `registry.create(rules=)` →
   `game.created.rules`) — no engine involvement, the engine never sees
   it. The game header's "what differs from the rulebook" line gains
   "no chat" when it is off. Solo games against AI get the default (on)
   and no toggle in the wizard's first cut: one human plus spectators
   is still a room.

2. **The event.** `chat.message {text, name}` with `seat` = the sender's
   seat (`docs/api.md` "Event types" table gets a row). Sent over the
   game websocket as `{"type": "chat", "text"}`; the server appends the
   event under the append lock like any other, so `?since=` resume,
   replay and the log get it for free. Rules on the way in, all
   answered with the socket's existing `{"type": "error"}`:
   - the caller's seat is not `null` — spectators read, never write;
     a knocked-out seat (`seat.out`) still talks, it is still at the
     table;
   - chat is on for this game (`game.rules.chat`), else refused —
     the composer is hidden but a hand-rolled client must not get
     around the host's choice;
   - `text` trimmed, non-empty, ≤ 500 chars, no more than N messages per
     seat per 10 s (a constant in the socket module, not an env var);
   - the game is not over — a finished game is a record, not a room.
   AI and CPU seats never send one (model policy: no spend on flavour).
   No editing or deleting; the stream is append-only and the record is
   the record.

3. **The client.** A chat panel in `GameView.tsx` — the log's sibling,
   not the log: chat lines *also* land in the log (they're events, and
   the log is the stream), but a player wants the conversation in one
   place with a composer under it. Collapsed by default on the phone
   the way the log is (`docs/board-ui.md` "chrome"), with an unread
   count on the toggle; open by default alongside the log on wide
   screens if it fits. Sender name from `game.created.seat_people` /
   the seat label; own messages right-aligned or just marked, whatever
   is cheapest. The composer shows only for a seated human with chat on
   (`seat !== null && rules.chat`); a spectator sees the same panel
   without it, and a viewer of a game with chat off sees no panel at
   all. Enter sends, nothing fancier. Replay (`Replay.tsx`) shows chat
   lines in its log at the point they were said — a replay of a public
   game is public, so the composer carries a one-line note that chat is
   part of the game record anyone who can watch can read.

4. **A spectator's view is exactly the participants' view of chat.**
   No hand-stripping applies — chat is public to the room by definition
   — but the same reading rule as the game: a private game's chat is
   readable by the people who can read the game, nobody else, and
   `game.spectators` cleared on going private lose it with their socket
   (`docs/multiplayer-pods.md` "Visibility"). `#share/<id>` and the
   coming Spectate viewer (`todo/spectate.md`) show it read-only like
   any spectator.

## Not in scope

- Chat between people outside a game (lobby, table join page, DMs) —
  a different feature with a different audience; one file if wanted.
  The table join page could reasonably get the same panel later, since
  the table has a broadcast already; not now.
- Emoji reactions, mentions, typing indicators, mute/block, reporting a
  message — the report queue (`docs/app-health.md`) already lets anyone
  report a game, which carries its events; that is the moderation path
  until there is a reason for more.
- AI seats talking. Owner policy says don't spend on it; if a pilot
  ever gets a voice it is its own file with its own cost line.

## Done looks like

A section in `docs/game-runtime.md` (or `docs/multiplayer-pods.md`,
whichever the change mostly touches — present tense: the setting, the
event, who may send, the limits, what a spectator sees) and this file
deleted in the same commit; `docs/api.md` gains the event row and the
client message. Tests: `test_app_ws.py` — a seated human's message
comes back to every socket on the game as a `chat.message` with the
right `seat`; a spectator's is refused with an `error` and appends
nothing; a game with `chat: false` refuses a seated human's; the rate
limit trips; a message after `game.finished` is refused; the event
survives `?since=` resume and `GET /api/games/{id}/events`. Client: the
existing two-browser Playwright shape (`server/tests/e2e/`) — one seat
types, the other seat and a by-code spectator both see it, the
spectator has no composer.
