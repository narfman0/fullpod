# Undo at a table with other people asks them first

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).
XMage's `ROLLBACK_TURNS` from a player at a multi-human table opens a
`USER_REQUEST_DIALOG` on every other human ("X wants to roll back N
turns — allow?"); the rollback happens when all have said yes
(`ADD_PERMISSION_TO_ROLLBACK_TURN`), is cancelled by the first no
(`DENY_…`, announced to everyone), and the requester must hold priority
(`GameController.sendPlayerAction`). Ours: `GameHost.rollback` is one
seat's call and rolls the whole table back with nobody asked — fine
against AI seats (`docs/game-runtime.md` Undo: "no permissions to grant,
CPU seats are never asked"), wrong at a table of friends
(`docs/multiplayer-pods.md`): one person's ↶ undoes everyone's turn
silently, including the turn a friend just took.

## What to build

Server, not engine: the undo websocket message at a table with ≥ 2
humans becomes a request — an `undo.requested {by, turns}` event to
the other human seats, a confirm decision on each of their boards ("<name>
wants to undo to the start of this turn — Allow / Deny") delivered
through the `DecisionRouter` like any question (it is not an engine
question, so it rides beside the seat's pending one, the way Concede
does), and the driver calls `rollback` only when all have allowed;
the first deny posts "Undo denied by <name>" to the table. A seat that
is out or disconnected past its grace counts as allowing. The requester's
own pending decision is re-asked after the rollback as today.

Event stream: `undo.requested`, `undo.answered {by, allow}`,
`undo.done`/`undo.denied` — replays and the history show the exchange.
Client: the ↶ button says "Asking the table…" while it waits; the
others get the confirm in the action bar.

Record in `docs/game-runtime.md` Undo and `docs/multiplayer-pods.md`.
