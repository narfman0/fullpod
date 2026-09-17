# Undo takes two clicks to start a turn over

Report `009462e808` (game `d4f5082bbb84`, `tester.a`): "I have to click
undo twice to start a turn over." The event stream shows two
`__undo__:0` `decision.taken`s on different request ids (`c22ab8eb…`,
then `f0dfdc0b…`) with a `Rolling back to start of turn 10` between and
after, and a fresh `decision.requested` in between: the first click is
answered but the client keeps showing a pending decision, so the player
clicks again.

`seat_loop.human_loop` handles `__undo__` by calling the engine's
`rollback` and then `next_decision` (`docs/game-runtime.md`); the client
sends `{type: "undo", turns}` (`web/src/api.ts`, `GameView.tsx`
`sendUndo(0)`). Reproduce from the report's replay-at-step, find whether
the second click is a client double-send or the server re-emitting the
pre-rollback request, and make one click roll the turn back.
