# Spectate: a top-level tab for live public games and their recent history, one viewer that scrubs the past and plays live when caught up

Owner (2026-09-18): "spectating a game is fun, and replay is interesting.
I'd like a top level spectate feature to focus on live, public games,
which also shows a recent history of public games for replay. I'd like to
merge replay and spectating to let people go back in time and replay up
to the current moment, while when you are caught up it should play live,
sort of like Twitch."

## What exists

Two viewers over the same append-only stream, reached from different
places, that don't know about each other:

- **Live** — `GameView.tsx` on `WS /ws/games/{id}?since=` with
  `seat: null` ("Spectating"; `docs/api.md` "The game websocket"). Only
  reachable by a table code (`POST /api/tables/{code}/watch`,
  `docs/multiplayer-pods.md` "Spectators by code") — there is no list of
  live games to pick from, and a solo public game has no code at all.
- **Replay** — `Replay.tsx` over `GET /api/games/{id}/events?boards=0`
  plus keyframes from `/board?at=` (`docs/board-ui.md` "History and
  replay", `docs/replay-notation.md`). Scrub, turn jump, 0.5–4×, any seat
  as point of view. Reached from History, People, a report's
  `#replay/<id>?at=`, and `#share/<id>` for a public game with no
  account. Opening a *running* game in it shows the stream so far, then
  stops: "reload to catch up" (`docs/share-replays.md` "Live or over").

Reading rules are already settled and must not move: a public game is
readable by any signed-in account (and its replay by anyone at all via
`/api/share/`); a private one is its participants' and the owner's
(`may_see`, `docs/share-replays.md` "Two rules, kept apart"). Spectate
is a new *listing*, not a new reading rule.

## What to build

1. **A Spectate tab** in the lobby (`Lobby.tsx`; sixth tab — check the
   labels still fit at 390 px, `docs/share-replays.md` "Client"). Two
   sections: **Live now** — public games in progress, newest first, with
   the seats, the decks, turn, and how long they've been going; and
   **Recent** — public games that finished in the last while, the same
   `GameList` rows History uses with a Watch action instead of Replay.
   One route behind it, `GET /api/spectate?limit=` →
   `{live: [GameSummary], recent: [GameSummary]}`, public games only, live
   from the registry, recent from disk; a hidden game
   (`hidden_games`) stays out of Recent the way it stays out of a
   person's listing. The live list should refresh while the tab is open
   (poll like the lobby's other lists, or the tables' broadcast if it is
   cheap to reuse). Keep the owner's `all=` view out of this — Spectate
   is what a visitor sees.

2. **One viewer, two modes.** Merge the replay's timeline into the live
   view (or teach `Replay.tsx` a socket — whichever is the smaller
   change; `GameView` already renders a seat-less viewer, `Replay`
   already owns cursor/keyframes/pov, and both draw the same `Table`).
   Opening a live game lands at the **live edge** — the latest stop,
   following the socket as events arrive, exactly what a spectator by
   code sees today. Scrubbing back leaves the edge: the timeline is the
   replay's, over the events buffered so far, and the socket keeps
   appending to the tail without moving the cursor. Play from a past
   point runs at the chosen speed until it reaches the tail, then snaps
   to live and stays there. A **Live** button (and the end of the
   scrubber) jumps back to the edge. When the game finishes the viewer
   is simply a replay of a finished game — no reload, no mode switch the
   viewer notices. A finished game opened from Recent is the replay as
   it is today; the same component, the tail just never grows.

3. **Point of view.** As today: any seat that recorded boards, hands
   stripped for seats that aren't yours — the socket already does this
   for a spectator, and `/board?at=` keyframes carry the seat's own
   hidden information only to that seat's owner. Verify that a spectator
   scrubbing to a keyframe gets the same hand-less view the live socket
   gives them, so going back in time never reveals more than being there
   did. Default POV: the seat that's acting, or seat 1; not "You", which
   a spectator has no claim to.

4. **Links.** `#spectate/<game_id>` opens the viewer, live or finished,
   and `#share/<id>` (no account) should open the same viewer so a shared
   link to a game in progress plays live instead of "reload to catch
   up" — which means a public, signed-out socket, or polling
   `/api/share/games/{id}/events?since=` for the tail. Polling is fine
   for the first cut; note the choice in the doc.

## Not in scope

- Chat, reactions, viewer counts, notifications when someone you follow
  goes live — follow-ups, one file each if wanted.
- Making private games watchable by invitation (`docs/share-replays.md`
  "Known limits" already parks this).
- A signed-out Spectate tab; the lobby stays behind sign-in
  (`docs/soft-launch-auth.md`). Only the viewer itself is open, and only
  for public games, as `#share/` already is.

## Done looks like

A doc record (`docs/spectate.md`, present tense: the listing route, the
viewer's two modes and how the cursor/tail interact, what a spectator can
and can't see, the signed-out choice) and this file deleted in the same
commit; `docs/share-replays.md` "Live or over" and `docs/board-ui.md`
"History and replay" updated to point at it. Tests: the route's listing
(public only, hidden respected, live vs recent), and a Playwright check
that a second browser opening a live public game from Spectate sees the
next event arrive and can scrub back and return to live
(`server/tests/e2e/`, alongside `skip_in_browser.py`).
