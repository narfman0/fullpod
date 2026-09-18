# "Always answer this the same way": remembered yes/no, trigger order and replacement choices

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).
XMage's client remembers three kinds of answer per game and the engine
supports each; we carry none:

- **Yes/no per ability** — every `ASK` ships `originalId` (the asking
  ability) and `autoAnswerMessage` (the question with the source's name
  replaced by `{this}`); the Swing client's right-click on Yes/No sends
  `REQUEST_AUTO_ANSWER_ID_YES/NO` (this ability) or `…TEXT_YES/NO` (any
  ability asking this text), and `HumanPlayer.chooseUse` answers from
  `requestAutoAnswerId`/`Text` without asking again;
  `REQUEST_AUTO_ANSWER_RESET_ALL` forgets. In Commander this is Soul
  Warden's "gain 1 life?" on every creature, a may-trigger every upkeep,
  a "reveal?" every draw — the `wardens-triggers` golden is a stack of
  exactly these. For a pilot every one is a model call today.
- **Trigger order** — `TRIGGER_AUTO_ORDER_ABILITY_FIRST/LAST` and
  `…NAME_FIRST/LAST` (right-click in the pick-trigger dialog): the engine
  orders that ability or every ability of that name without asking;
  `autoOrderTrigger` (default true) already merges identical triggers.
  Our "Auto-order" answers one run of prompts and remembers nothing
  (`board-ui.md` "Trigger order: Auto-order").
- **Replacement effect order** — the engine's own choice carries a
  "Remember answer" special (an answer prefixed `#`), kept in
  `autoSelectReplacementEffects` with `useSameSettingsForReplacementEffects`
  (default true); `RESET_AUTO_SELECT_REPLACEMENT_EFFECTS` clears it. We
  drop the special (`DecisionRenderer.choice` reads `getKeyChoices` only).

## What to build

Seat: forward `original_id` and `auto_answer_text` on `GAME_ASK`; a
`remember` argument on `choose_action` (`{choice: "yes", remember:
"ability"|"text"}`) that answers and then sends the matching
`REQUEST_AUTO_ANSWER_*` through `player.sendPlayerAction`; `trigger_order`
likewise (`{choice: idx, remember: "first"|"last"}`); the `#`-prefixed
answer for the replacement choice when its `isSpecialEnabled`. A `set
{forget_answers: true}` for the reset actions. All engine-side memory —
the seat stores nothing, so a resume (`docs/save-resume.md`) replays
the remembered answers as the engine's own non-questions, which is what
the record already shows for auto-ordered triggers.

Bridge/client: the confirm panel's Yes/No get a hold gesture ("Always
for this ability" / "Always for this question") the way Pass has "Pass
until…"; a "Forget remembered answers" entry in the game menu. The
decision is logged once with "(remembered)" so the history reads right.
Pilot: `routine` answers a remembered ask without a model call — the
memory is the pilot's own map, keyed the same way, set by the model
saying "always" in its answer (an `always:yes` option id alongside
`yes`).

Record in `docs/board-ui.md` beside Auto-order and Two-way questions.
