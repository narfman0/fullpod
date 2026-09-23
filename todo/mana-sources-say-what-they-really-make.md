# A mana source says what it really makes, so Mana Reflection counts — on the payment plan and in the prompt

Report `3b9a9dfa92` (matt, on `fullpod-dev`, game `b5637ff6bf03`, T27
paying `{2}{G}{G}` for Momentous Fall with Mana Reflection on his board):

> When prompted to pay the game does not take into account mana doublers
> like Mana Reflection.
>
> I expect the game to understand that if I have a mana doubler like Mana
> Reflection on the board then the prompts that force me to pay for a
> spell or ability should take the extra mana into account

## What is wrong

Mana Reflection is a `TAPPED_FOR_MANA` replacement effect
(`Mage.Sets/.../ManaReflection.java`): the mana is doubled when the
permanent is tapped, not in the ability's printed text. Two places count
a source's mana without it, and both read the printed value:

- **The engine seat plans over raw net mana.** `SeatPlayer.sources()`
  builds every `AutoPay.Output` from `ability.getNetMana(game)`
  (`Mage.Player.Seat/.../SeatPlayer.java:375`), which is what the ability
  says before any replacement. With Reflection out, a Forest counts as
  one `{G}` when tapping it makes two, so a cost the board pays with two
  taps looks like it needs four: `AutoPay` finds the payment ambiguous or
  unpayable and asks a person a question the rules had already answered.
- **The board tallies the printed rules text.** The mana prompt's choices
  carry the ability string (`DecisionRenderer.mana()`,
  `DecisionRenderer.java:747` → the option's `detail`), and the client
  parses it (`web/src/game/manaPay.ts` `parseProduced`, used by
  `useDecision.ts:439`). So the bar reads "3 of 4 mana" for a selection
  that makes six, and **Pay** stays disabled
  (`DecisionPanel.tsx`, `disabled={!manaSelected.length || !manaTally.covered}`)
  until the player taps lands they don't need to tap.

The client parser is the design rule's fault line (`AGENTS.md`: the engine
owns the rules): a printed ability is not what a source makes, and no
amount of text parsing in the browser can know that. The same gap is
every other mana replacement — Nyxbloom Ancient, Caged Sun, Mirari's
Wake, Zendikar Resurgent, Heartbeat of Spring.

## The shape

`ManaOptions` already applies the replacement when it simulates a tap
(`Mage/.../ManaOptions.checkManaReplacementAndTriggeredMana`, over
`game.createSimulationForPlayableCalc()`), so the engine answer is reuse,
not new rules code:

1. **Seat**: one helper that returns what an activated mana ability would
   actually add, replacements applied, computed over one simulation per
   prompt. `SeatPlayer.sources()` uses it in place of `getNetMana` — that
   alone makes `AutoPay` right, and a doubled board stops asking.
2. **Seat → bridge → board**: each `tap_source`/`mana_source` choice
   carries what it makes (`produces: "{G}{G}"`) beside the printed
   `ability`; `bridge_protocol` puts it on the `DecisionOption`, and
   `useDecision` tallies from it, keeping `parseProduced` as the fallback
   for an option that doesn't carry one (an older engine, a replay).
3. **Board**: when what a source makes differs from what it reads, the
   button says so — the player should see the doubler in the prompt, not
   just feel it.

Proof: a seat-harness game with Mana Reflection and a Forest (the engine
half), a `bridge_protocol` test for the field, and the e2e resume run.
Engine-surface change, so: its own clone, pin and tag
(`docs/engine-ui-surface.md`, `docs/engine-fork.md`). Records to update
when it lands: `docs/board-ui.md` "Paying with several sources",
`docs/engine.md` (AutoPay), `docs/engine-ui-surface.md` (`PLAY_MANA`).
