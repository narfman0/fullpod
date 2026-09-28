# "Pass until the stack resolves" and "Pass all" keep passing through the triggers that resolving the stack itself adds, and stop only when a seat responds

Owner (2026-09-28, a Meren of Clan Nel Toth game): "between stack
resolves, the pass dialog came back. then when ai was done, it went back
to the stack. it should just think and block." Expected: after one
"pass through this stack", the table just shows the CPUs thinking until
the stack is gone; the question does not come back at every item.

Report `4e5cd87f03` (matt, game `97c0f41ad854`, still `new` in the
fullpod-dev queue — take it with this file) is the same shape in the
reporter's words: "What does 'Pass All' actually do? It seems like it
should pass on all triggers on the stack until the stack is cleared, but
it only seems to pass on a single stack object." Its capture: seq 390 a
priority window with 2 items → `Pass — holding for the stack to
resolve` → seq 394 a priority window with 3 items, asked. One held pass,
then the prompt. `todo/auto-order-stops-after-one-trigger.md` filed that
as the server-side hold working as designed; the owner's game says the
design is what is wrong.

## Cause (design, both levers)

Both "pass through the stack" levers end the moment an item they did not
see when armed is on the stack:

- the server hold, `PassUntil.covers` (`bridge_protocol.py` ~line 820):
  `stack_resolves` holds only while `_stack_keys(result) <= armed_stack`;
- the client's "Pass all", `useDecision.ts` (`passingAll` effect, ~line
  411): the same subset rule over `stackKey`. (It also ends after one
  answer on the null-`pending` render — that bug is
  `todo/auto-order-stops-after-one-trigger.md`, fix 1; fixing it alone
  leaves this stop.)

The rule reads a new item as "someone responded" (`docs/board-ui.md`
"Pass all", "Hold Pass"). In a Meren game — or the Scute Swarm and
Avenger of Zendikar games in the other two reports — resolving an item
is what puts the next ones on: a creature dies, Meren triggers; a token
enters, something else triggers; a land drops, every Swarm triggers.
Nobody responded. Nobody made a decision. The hold ends at the first of
those, the person is asked, presses the same thing again, and the run is
one pass long at every step. What they see is exactly the report:
prompt, CPUs think (the waiting bar), prompt with the stack again.

## Fix

Distinguish *a response* from *a consequence*. A seat responding is a
spell cast or an ability activated during the run — a decision by a
seat. A triggered ability joining the stack is the stack resolving.

1. **The item says which it is.** `_stack_item` (`bridge_protocol.py`
   ~line 473) carries name, source, text, owner, targets; nothing says
   spell / activated / triggered. The bridge's stack view
   (`BridgeCardFormatter.buildStackItems`, `docs/engine-ui-surface.md`)
   has the `StackObject`'s class to hand — `Spell`, an
   `ActivatedAbility`, a `TriggeredAbility` — so a `kind:
   "spell" | "activated" | "triggered"` on the item is an engine-lane
   field on the stack item (serial, own `engine/mage` clone, pin bump),
   surfaced by `_stack_item` and `StackItem` (`web/src/types/game.ts`).
2. **The rule.** `covers` for `stack_resolves`: pass while every item not
   in `armed_stack` is `triggered`; end at the first new `spell` or
   `activated` (any seat's — the person cannot act while held, so it is
   always someone else's). Same rule for "Pass all", or — better — make
   "Pass all" send `pass_until: stack_resolves` and delete the client
   effect: one rule, one code path, every pass on the stream as a held
   pass, survives a reload (`docs/board-ui.md` already notes the client
   and server keys are the same on purpose). The `canPassAll` button
   stays; only what it sends changes.
3. **Not a change**: a hold still never eats a real decision — a
   trigger that asks *the person* something (a target, a may, an order)
   is asked as today, and the hold survives it.

An opponent's own triggered ability can still be a threat the person
would have answered — but that is true of every trigger on the armed
stack too, and the person said "nothing here is worth a response" when
they armed it. The lever the person still has is Stop.

What this does not fix: each of those triggers still costs every CPU a
think — `todo/cpu-thinks-at-every-trigger-of-a-held-stack.md` is the
"then when AI was done" half of the owner's sentence.

Lane: engine (the item kind) then server + product.

## Verify

`bridge_protocol` tests: a `stack_resolves` hold armed at 2 items covers
a result with a third `triggered` item and does not cover one with a
third `spell`. Seat harness or Free practice with Meren (or two Soul
Wardens and a token maker): arm "Pass until the stack resolves" once
with several triggers up — the log shows held passes through every
trigger the resolution adds and no question until the stack is empty;
cast an instant from another seat mid-run and it stops there. Then the
reporter's replay (`/#replay/97c0f41ad854?at=390&pov=You`).
