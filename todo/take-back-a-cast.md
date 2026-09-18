# Take back a cast: XMage's UNDO restores the bookmark from before your last cast or activation, until you pass

Found by the engine-vs-product pass (2026-09-18). `docs/engine-ui-surface.md`
lists `PlayerAction.UNDO` as "same in effect" as our mana prompt's
Cancel. It is not. `PlayerImpl.cast` and `activateAbility` set
`storedBookmark` to the state before the cast (`game.bookmarkState()`),
`GameImpl.undo(playerId)` restores it while it is set, and
`PlayerImpl.pass` clears it — so XMage's Undo button takes back the spell
you just cast, with the mana that paid for it, right up to the moment
you pass priority (a land drop clears it too: "prevent undo after
playing a land"). Ours is `rollback` to the start of a turn, so a
misclicked cast in the middle of a big turn — the wrong target chosen,
the wrong spell tapped with the last mana — costs the whole turn's
replay, and at a table it costs everyone an "allow the undo?" question.

## What to build

- **Seat**: `take_back {game_id, seat}` → `game.undo(player.getId())`,
  allowed only when the seat holds priority with `storedBookmark != -1`
  (the engine's own condition); the result says whether it took. The
  seat's pending question is the priority window the cast left it at; it
  is forgotten the way `rollback` forgets (`clearPending` on the stale
  one) and the engine asks afresh. The record gets a `decision` with a
  `take_back` response so a resume replays it.
- **Renderer**: the priority window after your own cast carries
  `can_take_back: true` (full control shows that window; under the
  default stops the seat passes it — `pin/2026-09-18e` — so the bar
  offers it on the next window you do see only while the bookmark is
  still set, which is until you pass).
- **Server**: websocket `{type: "take_back"}` beside `undo`; no table
  consent — nothing of anyone else's has happened yet (the engine's
  rule, not ours).
- **Client**: "↶ Take back" on the action bar for that one window;
  the header's Undo stays the turn rollback. Log line "Took back
  Lightning Bolt".
- Record in `docs/game-runtime.md` "Undo" and correct the UNDO row in
  `docs/engine-ui-surface.md`.
