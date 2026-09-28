# "Auto-order" is one answer that orders the whole run of triggers, not one round trip per trigger

Report `b1e2a45dc3` (matt, 2026-09-27, game `208104087c7d`, T41):
"Auto ordering only auto seleects one trigger to place on the stack".
Expected: "It should select the order for all pending stack objects".
World Shaper returned five lands; every Avenger of Zendikar copy on the
board triggered on each, and the engine asked "Pick triggered ability
(goes to the stack first)" once per remaining trigger — 15 `target`
prompts, all options `ref.kind "ability"`. The client-side half (the mode
ending on the null render between prompts, so the button had to be
pressed once per prompt) is fixed: `docs/board-ui.md` "Trigger order:
Auto-order". What is left is the report's real ask.

## Fix (engine + product)

One answer that orders the whole run. The engine already remembers a
trigger order (`docs/engine.md` "Remembered answers": `choose_action {…,
remember: "first" | "last"}` → `TRIGGER_AUTO_ORDER_ABILITY_FIRST/LAST`),
but by *ability*, and each copy of a card is its own ability — fifteen
Avengers would still be fifteen prompts. XMage's `HumanPlayer` also keeps
a by-rule-text order (`TRIGGER_AUTO_ORDER_NAME_FIRST/LAST`) and an "order
the rest automatically" switch (`autoOrderUse`); exposing one of those on
`choose_action` (seat module, `docs/engine.md`) lets "Auto-order" be a
single round trip — the first option with `remember`, and the engine
orders everything that follows. Check what `bridge_protocol.py` line ~81
means by "identical ones were already auto-ordered away engine-side":
these fifteen had identical text and were all asked.

Lane: engine (serial, own `engine/mage` clone) then product.

## Verify

Free practice with several of your own triggers at once (Avenger of
Zendikar plus a fetch, or two Soul Wardens and a creature entering):
press "Auto-order" once — one `decision.taken` in the log, the rest of
the triggers go on the stack with no further prompt. Then the reporter's
replay (`/#replay/208104087c7d?at=2931&pov=You`).
