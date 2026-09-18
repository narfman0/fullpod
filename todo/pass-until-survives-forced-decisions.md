# "Pass until…" keeps holding through a forced decision, with a "Stop holding" control

Follow-on to the "Pass until my turn" fix (owner, 2026-09-18: "seemingly
doesn't work"; `docs/board-ui.md` "Hold Pass"). The hold now passes the
opponents' spells on the way, which was the whole problem; what remains is
the other rule from the first cut, kept on purpose: a decision that isn't
plain priority — blocks when an opponent attacks, a target one of their
spells makes you pick (Eye of Doom), a may-ability, a trigger to order —
is asked, and the hold is dropped with it. Against an opponent who attacks
every turn, "Pass until my turn" therefore reaches blocks every turn and
the End Turn stop after them is asked again: not broken, but not what the
label promises either.

## What to build

- **The hold survives a forced decision.** The question is asked as
  usual (never eaten); once answered, the loop goes back to passing plain
  priority windows until the chosen window. This is XMage's own model:
  F9 stays armed through blocks and targets, and only your next turn — or
  F3 — clears it. `seat_loop.human_loop`: don't pop the hold on "not
  covered"; pop it on "reached" only. `stack_resolves` is the exception
  that stays as it is (its premise is the stack it was armed against; a
  new item on it is the end of that premise).
- **A way to cancel.** A hold that survives blocks needs an escape hatch,
  because after blocks the driver resumes passing at once and a player
  who now wants a combat trick has no window to say so. Two places:
  - the waiting bar while holding (`Passing — holding for your turn…`)
    gets a `Stop` link, sending `{"type": "pass_until", "until": null}`
    on the socket; the server pops the hold with no pending decision
    needed, and the driver's next window is asked as usual;
  - a forced decision asked *during* a hold says so in the action bar
    (`Still holding for your turn after this · Stop`), so the player can
    drop the hold before answering blocks. The client cannot derive
    "armed" from the stream once passes stop being the last decision
    events, so the `decision.requested` meta carries `holding: <label>`
    when the driver asks with a hold armed (`decision_meta` is the seam).
- **The log.** The cancel is a player action: an `engine.message` for the
  seat (`Stopped holding`) or a `decision.taken` without a request id,
  whichever reads better in the replay; `useGameRecord.holding` must end
  on it, since the last decision event would otherwise still be a held
  pass.

## Not this

- No re-arming after `reached`: the chosen window is where the player
  wanted to be.
- Not a change to what counts as a real decision (`PassUntil.covers`):
  the "never eat a real decision" rule stands.
