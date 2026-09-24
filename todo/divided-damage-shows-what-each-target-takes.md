# Dividing damage says what each target takes, so "all 3 on that one creature" is an obvious thing to do

Reported by matt on `fullpod-dev` (`1b5b03b189`): "I wanted to target the
same creature 3 times with Inferno Titan's ETB of splitting up 3 damage
as I choose." Expected: "I expected to be able to target the same
creature more than once." Game `c1198c87af91`, turn 28, decision
`1c0f9227062b482c87c2d42eb12ba575`.

## What he was actually shown

Two `target` decisions in a row, from XMage's divided-damage loop
(`HumanPlayer.chooseTargetAmount`, the custom select loop at
`HumanPlayer.java:1113-1160`):

```
kind target  required true   can_cancel false
  "Select targets (selected 0 of 3, min 1) to divide 3 damage"
  → matt picks Gadrak, the Crown-Scourge

kind target  required false  can_cancel true  done_text "Done"
  chosen ["p116"]
  "Select targets (selected 1 of 3, min 1) to divide 3 damage"
  options: … Gadrak is gone from the list …
```

He is one tap from what he wanted — Done with one target chosen puts all
3 damage on Gadrak — and nothing on screen says so. What he sees instead
is the creature he picked disappearing from the list, which reads as
"the game won't let me do this".

## What is and isn't a rules limit

Rule 601.2d: each target of a divided effect must be a *different*
object and must receive at least 1. So "the same creature three times"
is genuinely not a thing, and the engine removing Gadrak from the
remaining choices is correct. "All 3 to one creature" is simply how the
rules spell it — choose one target, it takes everything. Our job is the
sentence, not the rule.

Note the engine's loop does treat a re-click as *unpick*
(`if (target.contains(responseId)) { target.remove(responseId); … }`),
but the already-chosen card is not in `possibleTargets`, so the client
never offers that tap. Whether unpicking should be reachable is part of
this task.

## What to build

The decision already carries everything needed: `chosen`, the total in
the message, `done_text`, and the stack item's `ability_text`. On a
divide-N prompt the bar should read what the division *currently is* and
what Done would do — "Gadrak takes all 3 · add another target to split
it" — updating as targets are added, and let a chosen target be tapped
again to take it back. The per-target split for two or three targets is
already a real decision kind afterwards (`multi_amount`, steppers,
`bridge_protocol.py:332`), so this is the step before it, not a new
mechanism.

The prompt text itself ("Select targets (selected 1 of 3, min 1) to
divide 3 damage") is XMage's, built in `HumanPlayer.java:1140` — the
readable sentence belongs on our side of the seam
(`bridge_protocol`/client), not in fork text.

Report to close: `1b5b03b189`. Answer him in his own terms when it
lands: you can put all three on one creature, here's where it says so.
