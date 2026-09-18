# Pass priority after your own cast unless you hold it — XMage's and Arena's default, not ours

A proposal from the engine-UI sweep (`docs/engine-ui-surface.md`,
2026-09-18); an owner decision, since it changes how every cast feels.

XMage's Swing client defaults `passPriorityCast` and
`passPriorityActivation` to **true** (`PreferencesDialog`): after you
cast a spell or activate a non-mana ability, `HumanPlayer.priority` sees
`getJustActivatedType()` and passes for you, unless you held priority
(Ctrl+click → `PlayerAction.HOLD_PRIORITY`, `holdingPriority`). Arena
does the same with its own hold. `SeatPlayer` uses
`UserData.getDefaultUserDataView()`, where both are **false**, and
`should_auto_pass` never fires on a non-empty stack — so at our table a
cast is followed by a second question, "Play spells and abilities" with
your own spell on top of the stack, whenever you hold anything playable
at instant speed (an empty window is passed silently by
`is_empty_priority_window`; mana sources alone don't count). Two taps
per spell for most of a game, and the log shows a pass the person never
meant as a decision.

The counter-case is real: holding priority to respond to your own spell
(cast, then a second spell on top; activate in response to your own
trigger) is a thing people do, and the current shape lets them without
any extra control. It is also what `Pass all` and the pass-until holds
are built around.

## Proposal

Default to XMage's behaviour — the seat's `UserData` gets
`passPriorityCast = passPriorityActivation = true` (a `SeatPlayer`
constructor change; `HumanPlayer` already implements the rest) — and add
a **hold** the person arms before the tap: the action bar's Pass button
already has a hold gesture ("Pass until…", `board-ui.md` Hold Pass); a
held *card* tap, or a "Hold priority" toggle in the bar, sends
`{type: "hold", on: true}` → `GameHost.holdPriority(seat)` →
`player.sendPlayerAction(HOLD_PRIORITY, game, null)` before the cast.
The engine clears it after one use (`holdingPriority = false` at the
next priority), which is exactly the Swing semantics. Full control
(`stops_for`) keeps asking at every window as today; the pilots keep
their own loop (a pilot answering "no" to its own stack costs a model
call it never needed — the default change saves that call too).

Record the decision in `docs/game-runtime.md` "Decisions in play" next
to the smart stops. Test: `test_seat_loop` for the hold message. Every
golden was recorded with the window asked and declined, so all of them
need regenerating (`docs/engine.md` "Golden games": a reviewed change)
and the diff should be exactly the missing decisions, nothing else — a
resume of an *old* record would diverge at the first cast, so the pin
that lands this is also the pin from which old games stop resuming
(`docs/save-resume.md`).
