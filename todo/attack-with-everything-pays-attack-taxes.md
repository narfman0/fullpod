# "Attack with everything" against an attack tax asks to pay for each creature, instead of silently attacking with nothing

Found investigating report `8c560a8728` (Propaganda), 2026-09-23. In
`AttackTaxTest` a person's seat answering `{"attackers": "all"}` with
Propaganda out got no "Pay {2} to attack?" question, no attack and no
message. Answering with the creature's id works (and is what the test
does now, with a comment saying why).

## Why (read in the code at pin `02918e6`)

- **XMage skips taxed creatures on "all".** In the "special" (All attack)
  branch of `HumanPlayer.selectAttackers` (~1905), any creature for which
  `checkIfThereArePayCostToAttackBlockEffects` is true hits `continue`.
  This is upstream behaviour (2016). It covers Propaganda, Ghostly
  Prison, Sphere of Safety, Windborn Muse, Norn's Annex and the rest.
  `declareAttacker` is never called for them, so the tax's own "Pay {X}
  to attack?" (`PayCostToAttackBlockEffectImpl.replaceEvent`, reached
  through `Combat.declareAttacker`) never runs. The engine then asks the
  attackers window again with those creatures still selectable.
- **Our batch clicks OK on that repeat.** `GameHost.batchAttack`'s "all"
  branch sends "special" and queues a `CONFIRM` step. `answerFromBatch`
  (~423) answers the next `SELECT_ATTACKERS` with `respondBoolean(true)`,
  which is the engine's OK, whether or not anything is attacking. The
  declaration ends empty.
- **XMage's desktop client** takes the same engine path but doesn't
  answer the repeat for you: the player sees the window again and can
  click the taxed creatures one by one. So upstream's "all" is a quiet
  partial attack, and ours is no attack.
- **What a person sees:** "Attack with everything" appears in the log, then
  nothing attacks, with no Pay question, no mana prompt and no
  explanation. On a mixed board the untaxed creatures attack and the
  taxed ones are silently left out. At a pod where only one defender has
  a tax, the same happens against that defender.

## What to build (seat only; `HumanPlayer` stays upstream's)

1. **Expand "all" into the per-creature batch when a tax applies.**
   In `batchAttack`, when any possible attacker has a pay-cost effect
   against the chosen defender (`checkIfThereArePayCostToAttackBlockEffects`
   with a `DeclareAttackerEvent`, under `gameLock`), don't send
   "special". Take the existing per-attacker path: the first
   attacker by `respondUuid`, then `ATTACKER` / `DEFENDER` steps for the
   rest (every id in `d.backing`, the engine's `possibleAttackers`, with
   the defender from `all>P2` when given), then `CONFIRM`. Each creature
   then goes through `declareAttacker(…, allowUndo=true)` and gets its
   Pay question. With no tax in play, keep "special": it is one engine
   call, and `PodAttackTest` pins the bare-"all" behaviour.
2. **Let the batch wait through a tax question.** In `answerFromBatch`,
   while the step is `ATTACKER` or `CONFIRM`, a "Pay … to attack?" ask
   and the mana prompt it raises during declare attackers go to the
   person without clearing the batch (return false, the way
   `PICK_DEFENDER` does). Then the batch carries on. Paid, the creature
   attacks. Declined, `declareAttacker`'s undo drops it and the next
   attacker goes. Today such a question interrupts the batch ("Combat
   declaration interrupted: …"), so even the by-id path probably shows
   that line and needs an extra Done. Confirm this in the test.
3. **Never click OK on a repeat that dropped someone.** A backstop for
   anything (1) doesn't foresee: the `CONFIRM` step doesn't auto-answer a
   repeat attackers window that still lists a creature from the batch
   that isn't attacking. It hands the window back with a system line
   naming it, e.g. "Grizzly Bears has an attack cost (Propaganda): tap
   it to pay".
4. **Docs:** `board-ui.md` "Attacking at a pod" (what "Everything" does
   with a tax in play) and `engine.md` next to the attack-tax paragraph.

## Tests (`AttackTaxTest`)

- `attack(...)` gets a way to answer with `"all"` as well as the Bears'
  id, records whether a "to attack?" question was asked, and collects
  seat chat (`PodAttackTest` shows how).
- `propagandaAttackWithEverythingAsksToPay`: Grizzly Bears plus Plains,
  Forest, Island, answer "all". Assert: asked to pay, the prompt lists
  the three lands, the opponent ends at 18, and no chat line says
  "interrupted". Today it fails: never asked, opponent at 20.
- Two Bears with mana for only one tax: the first is paid, the second is
  declined, and the opponent ends at 18. This covers the
  undo-and-continue path in (2).
- The by-id test keeps passing and gains the "no interrupted line"
  assertion.
