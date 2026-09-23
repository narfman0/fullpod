# Paying an attack tax (Propaganda, Ghostly Prison, …) lists your lands: the mana prompt during declare attackers offers only Cancel today

Report `8c560a8728` (fullpod-dev, matt, 2026-09-23, game `85384a5c4141`
at seq 1337, T35 Declare Attackers, pin `3ab59c0`; still true at
`da7b87c`):

> My opponent has Propaganda in play and the game is not allowing me to
> tap any of my lands to pay for it so I can't attack the player
>
> Expected: I expect to be able to tap lands during combat to produce
> mana so I can pay for Propaganda.

## What happened

Matt declared attackers (seq 1326, seven creatures; then 1333, three). The
engine asked "Pay {2} to attack?" (Propaganda), matt said yes, and the
mana prompt that followed (seqs 1330 and 1337, `kind: mana`, `cost:
{2}`, `paying_for: Propaganda`) had one option: **Cancel**. His board
at seq 1324 had Arcane Signet and six lands untapped. Cancel dropped the
declaration back to the attackers question, so he could not attack
Zndrsplt at all. His Mayael activation a moment earlier, in the main
phase, listed the same sources normally (seq 1290).

## Why (engine, at the pin)

- The seat builds a mana prompt's choices from the view's playable list:
  `DecisionRenderer.mana` walks `view.getCanPlayObjects()`, which
  `viewFor` sets from `player.getPlayableObjects(game, Zone.ALL)`.
- `PlayerImpl.getPlayable` returns an empty list while
  `shouldSkipGettingPlayable` is true. `SILENT_PHASES_STEPS` names
  `DECLARE_ATTACKERS` / `StepPart.PRE`, which is where attack costs are
  paid (`PlayerImpl.declareAttacker` → the "pay to attack" replacement
  effects). Upstream's reason is a client optimisation. XMage's own
  client doesn't need the list to pay: you click a land and
  `HumanPlayer.playManaHandling` takes the permanent's id.
- Auto-pay doesn't cover it for a person: `SeatPlayer.playManaHandling`
  plans over clean sources, finds {2} payable in several ways (ambiguous),
  and with `askWhenAmbiguous` hands the choice to the prompt. The prompt
  is then empty.

So every "pay to attack" card fails for a human seat in the same way:
Propaganda, Ghostly Prison, Sphere of Safety, Windborn Muse, Norn's
Annex, Collective Restraint, Archangel of Tithes (attack side), Baird,
Koskun Falls, and the rest. They are Commander staples, so this is
common. Blocking costs (War Cadence) are asked at `DECLARE_BLOCKERS`,
which is not a silent step. Check that they list sources, not assume it.
CPU seats pay through their own path, and a pilot through auto-pay
(`cleanOnly` false, not ambiguous-asks), so this is a human-seat bug.
Confirm the pilot path once in the test below.

## What to build (fork, `Mage.Player.Seat`)

- `DecisionRenderer.mana` enumerates the paying player's own sources
  directly, the way `SeatPlayer.sources` already does for auto-pay:
  untapped permanents it controls and their
  `getUseableManaAbilities(perm, Zone.BATTLEFIELD, game)`, skipping the
  object being paid for. The option shape stays as it is
  (`tap_source` / `mana_source`, the permanent's short id as the
  backing), so `HumanPlayer.playManaHandling` receives the same answer
  it does in the main phase. Keep the playable list as a cross-check
  or drop it. Either way, the prompt must not depend on
  `getPlayable` being computed in this step.
- Non-battlefield sources that `getCanPlayObjects` covers today (a mana
  ability on a card in hand or the command zone, if any is ever offered)
  keep working. Compare the new list with the old one on a main-phase
  payment in the harness so nothing is lost.
- Harness test (`SeatTest`/`AutoPayGameTest` style): the opponent has
  Propaganda, the seat has two untapped lands and a creature, declares
  the attack, answers yes, gets a mana prompt listing both lands, taps
  them, and the creature is attacking. Add a second case with a pilot
  seat (auto-pay) to pin that path. Optionally cover Ghostly Prison with
  two attackers (a {2} prompt per attacker).
- Upstream: the bug is ours (the seat's renderer), not XMage's, so no
  upstream PR. The same fork-only rule as the rest of
  `Mage.Player.Seat`.
- Pin bump, goldens re-recorded (the rendered prompt shape changes only
  in steps no golden reaches today; re-record anyway), `docs/engine.md`
  or `board-ui.md` where mana prompts are described, and
  `reports done 8c560a8728`.

## Not this

- Not a change to `SILENT_PHASES_STEPS` upstream: it keeps the playable
  calculation, and its highlighting, out of the declare-attackers step
  for XMage's own client. Our prompt just shouldn't lean on it.
