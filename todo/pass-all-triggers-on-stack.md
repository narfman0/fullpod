# Let a player pass priority on every trigger in one shot, not one stack item at a time

Playtester feedback (Matt, 2026-09-18, not filed as a report — a chat
suggestion): "when given priority on a stack that has multiple triggers
on it, you should be able to pass on all triggers to let them all
resolve and clear the stack."

No existing report on this (checked `GET /api/reports` on `fullpod-dev`;
nothing matching) and no open `todo/` item covers it.

## Current shape

`bridge_protocol.should_auto_pass` already auto-passes a routine, empty
priority window — but it explicitly refuses whenever `result.get("stack")`
is non-empty (`bridge_protocol.py:260`, "never … when the stack is
non-empty"): a non-empty stack is defined as "something to respond to,"
so the client always stops and asks. When five of your own triggers
went on the stack together (five Soul Warden pings, say), that's five
separate "(top) will resolve — respond or pass" prompts
(`StackView.tsx`, priority bar text) each needing its own tap, even
though the player has nothing to add at any of them.

This is a different case from `should_auto_pass`'s heuristic: that one
is silent and automatic by design; this is the player explicitly saying
"I have no responses queued for any of these, clear it" — closer to
Arena's "pass until the opponent acts," but scoped to draining the
current stack rather than skipping to the opponent's turn.

## What to build

A "Pass all" action, offered only on a `"priority"` decision whose
`meta.stack` (`decision_meta`, `bridge_protocol.py:192`) has more than
one item, that answers `"no"` (pass) repeatedly — either:
- server/driver-side, looping the seat's own pass answers until the
  stack is empty or a decision comes back that isn't plain priority
  (something requires a real choice — a trigger with a target, an
  opponent casting in response, combat) at which point it stops and
  surfaces that decision normally; or
- client-side, same loop over successive WS round trips.

Stop conditions matter more than the happy path here: never eat a
decision that isn't `"priority"` with a stack (a target, a mana payment,
a may-ability's yes/no can look like a pass-shaped prompt but isn't one
to auto-answer), and stop the instant a new stack item appears that
wasn't there when "Pass all" was pressed (someone responded). Log it
distinctly from `should_auto_pass`'s silent skip (that one has no
`decision.taken` visual; this one should read in the log as a batch of
explicit passes, since the player asked for it) so a replay doesn't look
like a stack drained itself.
