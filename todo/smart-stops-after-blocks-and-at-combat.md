# Smart stops ask after your blocks and at beginning of combat: the defender's tricks, the tapper's window

Found by the engine-vs-product pass (2026-09-18). `bridge_protocol`'s
stops are `STOPS_YOUR_TURN = {Precombat Main, Postcombat Main, Declare
Blockers}` and `STOPS_THEIR_TURN = {Declare Attackers, End Turn}`, pinned
by `test_their_turn_stops_at_attackers_and_end_only`. Every other
priority window with something castable is passed by `should_auto_pass`
(`seat_loop`). The engine asks at every one of them (the `satoru-ninjutsu`
golden has eleven Declare Blockers windows); the server answers "no".
What a person therefore cannot do without full control:

- **Pump, fog or trick after blocking on an opponent's turn.** The
  window after blocks are declared is the defender's classic one; it is
  Declare Blockers on *their* turn, not in the set. Blocking then
  casting a combat trick is impossible.
- **Act at beginning of combat, on either turn.** Tap down their
  attacker before attacks, or their blocker before yours: Begin Combat
  is never a stop. On your own turn a tapper can only be used in main
  phase 1, which telegraphs it.
- **Act in an upkeep** — activate before the draw, respond to an upkeep
  trigger with a spell — Upkeep is never a stop (a trigger on the stack
  does stop, since a non-empty stack always asks).

XMage's own client stops at every window unless the player skips with
a key; Arena stops wherever the player holds an instant-speed play.
Ours is the narrowest of the three.

## What to build

- Add to `STOPS_THEIR_TURN`: Declare Blockers when this seat declared
  at least one block this combat (the seat loop knows: it just sent
  `blk:`), and Begin Combat when the seat has a non-mana play. Add Begin
  Combat on your own turn under the same condition. Upkeep stays passed
  unless full control (rare, and a stop there would fire every turn).
- "Has a non-mana play" is what `is_empty_priority_window` already
  computes the negative of: reuse it, so a Begin Combat with only lands
  to tap is still passed.
- Update the two stop tests and `docs/game-runtime.md` "Smart stops";
  say in `docs/board-ui.md` "Hold Pass" that a hold still passes these.
- Consider, separately, exposing the stops as a per-seat setting like
  XMage's phase checkboxes (`UserSkipPrioritySteps` is the engine's
  shape for it; ours are server-side), so a person who wants their
  upkeep can have it without full control.
