# "Auto-order" and "Pass all" stop after one answer, because the pending decision is null for a render between the answer and the next question

Report `b1e2a45dc3` (matt, 2026-09-27, game `208104087c7d`, T41):
"Auto ordering only auto seleects one trigger to place on the stack".
Expected: "It should select the order for all pending stack objects".

## What the capture shows

World Shaper returned five lands from the graveyard; every Avenger of
Zendikar copy on the board triggered on each, and the engine asked "Pick
triggered ability (goes to the stack first)" once per remaining trigger.
The window holds 15 such `target` prompts (all options `ref.kind
"ability"`), each answered `idx:0` about 0.45 s after it arrived — the
same interval every time, i.e. one click per prompt. `decision.taken` for
one prompt (seq 2920) and `decision.requested` for the next (seq 2921)
are two events ~60 ms apart.

## Cause (product)

`web/src/game/useDecision.ts`, the `autoOrdering` effect (around line
384): it answers the current trigger-order prompt with `idx:0` and is
meant to keep doing that "until a decision that isn't one arrives"
(`docs/board-ui.md` "Trigger order: Auto-order"). But `pending`
(`useGameRecord.ts` ~line 70) is derived from the event list — the newest
unanswered `decision.requested` for the seat — and the two events above
arrive as two WebSocket messages (`api.ts` `onmessage` appends one event
per message), so the client renders once with `pending === null` in
between. The effect reads `!isTriggerOrder(null)`, calls
`setAutoOrdering(false)`, and the mode is over after exactly one answer.
The button comes back on the next prompt, so the reporter clicked it
fifteen times.

"Pass all" (same file, the `passingAll` effect around line 411) has the
identical shape: `!isPriorityWithStack(pending)` on the null render ends
it after one pass. Nobody has reported it in those words yet (report
`4e5cd87f03` turned out to be the server-side hold, working as designed),
but it is the same bug and the same fix.

## Fix

1. **Now, product only:** a null `pending` is not "a decision that isn't
   one". Both effects keep their mode while `pending` is null and end it
   only on a decision of another kind (or `game.finished`, or the
   connection going away). Guard against a stale mode with the
   `request_id` de-dupe they already have.
2. **The report's real ask, engine + product:** one answer that orders the
   whole run. The engine already remembers a trigger order
   (`docs/engine.md` "Remembered answers": `choose_action {…, remember:
   "first" | "last"}` → `TRIGGER_AUTO_ORDER_ABILITY_FIRST/LAST`), but by
   *ability*, and each copy of a card is its own ability — fifteen
   Avengers would still be fifteen prompts. XMage's `HumanPlayer` also
   keeps a by-rule-text order (`TRIGGER_AUTO_ORDER_NAME_FIRST/LAST`) and an
   "order the rest automatically" switch (`autoOrderUse`); exposing one of
   those on `choose_action` (seat module, `docs/engine.md`) lets
   "Auto-order" be a single round trip — the first option with
   `remember`, and the engine orders everything that follows. Check what
   `bridge_protocol.py` line ~81 means by "identical ones were already
   auto-ordered away engine-side": these fifteen had identical text and
   were all asked.

Lane: (1) product; (2) engine (serial, own `engine/mage` clone) then
product.

## Verify

No web test runner yet (`todo/web-test-runner.md`), so by hand in Free
practice: several of your own triggers at once (two Soul Wardens and a
creature entering, or Avenger of Zendikar plus a fetch), press
"Auto-order" once — the log shows every `decision.taken` with no click
between and the button never reappears mid-run. Same for "Pass all" on a
stack of several items. Then the reporter's replay
(`/#replay/208104087c7d?at=2931&pov=You`).
