# Convoke, delve and improvise can't be paid: the mana prompt needs the engine's "Special" answer

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18),
from the code path, not a report — nobody has cast a delve spell at a
table yet.

XMage pays alternate mana costs through *special actions*: each pass of
`ManaCostsImpl.pay` calls `ManaUtil.addSpecialManaPayAbilities`, which
registers a `ConvokeSpecialAction` / `DelveSpecialAction` /
`ImproviseSpecialAction` / `AssistSpecialAction` in
`game.getState().getSpecialActions()` for that payment, and `GameView.special`
turns true. The Swing client's mana prompt shows a "Special" button; the
answer is the string `"special"` (`HumanPlayer.playMana`:
`response.getString().equals("special")` → `activateSpecialAction(game,
unpaid)` → a `CHOOSE_ABILITY`-shaped choice among the actions → the
action's own target prompt, "creature to tap for convoke" → back to the
mana prompt with less owed). The same string is what `GameHost.batchAttack`
already sends for "All attack".

Our mana prompt (`DecisionRenderer.mana`) offers sources and pool mana
only; `GameHost.chooseAction` on `GAME_PLAY_MANA` takes an index, a short
id or `no`. So:

- A person with a convoke spell lit (`getPlayable` counts creatures as
  mana for it) taps it, `AutoPay` finds the lands can't cover it, the
  prompt comes up with no way to convoke, and the only exit is Cancel —
  or, with no land at all, `SeatPlayer` cancels for them ("no mana source
  can pay it") before any prompt.
- A pilot answers every mana prompt "no" (`pilot.routine`), so it never
  delves either.
- Channel, Quenchable Fire and the other six cards with a *priority-window*
  special action (`CreateSpecialActionEffect`, `UnlessPaysDelayedEffect`)
  are the same string at a `SELECT` window; `getPlayable` does not list
  them. Rare; do them in passing.

## What to build

Seat: when `getSpecialActions().getControlledBy(seat, true)` is non-empty
at a `PLAY_MANA` prompt, add one choice per action — `choice_type:
"special"`, `name` from the action's rule ("Convoke", "Delve") — backed
by `"special"`, and let `answerChoice` send it as a string. Same at
`SELECT` for the non-mana ones (`GameView.special`). The follow-up
`CHOOSE_ABILITY` that picks among several actions renders as today.

`AutoPay`: a payment whose spell has a mana-paying special action
available is *ambiguous* for a person's seat (tapping lands is not the
only way), so it asks instead of paying silently; the "nothing can pay"
cancel must not fire while a special action exists. A pilot keeps its
plan; the special action is for when the plan isn't payable — leave that
to a later pass rather than teach the planner convoke math.

Bridge/client: `_choice_label` "Convoke…"; the mana panel shows it as a
button beside Cancel; `pilot.routine` no longer auto-cancels a mana
prompt that has a special choice (the model sees "Delve" as an option;
the safe default stays "no").

Test: `AutoPayGameTest` cheat-boards with a convoke spell and only
creatures, a delve spell with a full graveyard; a scenario golden
(`docs/engine.md` "A scenario golden") that convokes and one that delves,
in the person's view. Record in `docs/engine.md` next to `AutoPay`.
