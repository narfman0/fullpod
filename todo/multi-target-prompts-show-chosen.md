# A multi-target prompt shows what is already picked, and its "Done" isn't labelled "Cancel"

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).

XMage asks for several targets one pick at a time: "Select target
creatures (selected 1 of 3)" comes round again after each pick with
`options["chosenTargets"]` (the ids picked so far — the Swing client marks
them selected; picking one *again* unpicks it, `HumanPlayer.choose`
"remove old target") and, once the minimum is met, `required` false and
`UI.right.btn.text = "Done"`.

What reaches the board today:

- `DecisionRenderer.target` forwards neither `chosenTargets` nor the
  button label; every already-chosen target is offered again as an
  ordinary target with nothing marking it, and tapping it silently
  *removes* it.
- The bridge turns `required: false` into a "Pass / decline" option and
  `DecisionPanel` labels it **Cancel** for every target prompt
  (`kind === "target" ? "Cancel"`). For "up to three" after one pick it
  means "Done with the one I chose" — and it works (the engine breaks the
  loop with the targets kept), but it reads as backing out.

## What to build

Seat: `chosen: [ids]` on a `GAME_TARGET` decision (short ids), `done_text`
from `UI.right.btn.text` when present. Bridge: `decision_meta` carries
`chosen` and, when the engine sent a label, the pass option's label is
that label ("Done") — the id stays `no` for pilots and replays (the
"Two-way questions keep their labels" rule, `docs/board-ui.md`). The
pilot's prompt lists the chosen ones as "already targeted: …" so a model
doesn't pick one twice.

Client: the chosen targets are `CardMarks.selected` on a `target`
decision (a tap on one un-selects it, which is the engine's behaviour —
say so in the action bar: "tap again to remove"); the count in the
message ("selected 1 of 3") stays. The "Done" button appears with the
engine's own text; "Cancel" only when the prompt is not required and
nothing is chosen yet.

Test: `charms-duel`-style scenario golden with a multi-target spell
(Arc Lightning: three targets, up to three) in the person's view;
`test_bridge_protocol` for the label and `chosen` in the meta.
