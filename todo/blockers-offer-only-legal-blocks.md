# Blocking offers only the blocks the rules allow: a creature that can't block the attacker (flying, "can't be blocked except by…") isn't offered for it, and an illegal pair never strands you on a Cancel-only question

Seen by the owner on fullpod-dev, 2026-09-23, game `c827ca01565e`
(1v1 against Firkraag, pin `da7b87c`): "I declared one blocker, then got
stuck with a cancel button."

## What happened

T9, Firkraag, Cunning Instigator (flying, haste) attacks. The blockers
window (seq 289) offers Gingerbrute and Slug Token as blockers, and
neither can block a flyer. The owner pairs Slug Token with Firkraag
(`blk:p219:p200`, seq 293):

- seq 295: the server's own note, "Slug Token can't block Firkraag,
  Cunning Instigator — the engine left it unassigned"
  (`seat_loop.unassigned_blocks`, after the fact);
- seq 296–297: XMage's follow-up for the Slug, "Select attacker to
  block", with no attackers in it, so the only option is "Pass / decline"
  (the Cancel);
- Cancel returns to the blockers window. The owner tries the same pair
  again (seq 300–304), gets the same dead end, and answers No blocks.

## Why

- The seat offers every creature XMage lists as a possible blocker
  (`DecisionRenderer`, the `blocker` choices ~line 401). XMage's list
  is "untapped creatures that could block something". It checks a pair
  only when the attacker is picked, in its "Select attacker to block"
  target, which filters by `Permanent.canBlock(attackerId, game)`
  (evasion and restriction effects).
- The batch (`GameHost.batchBlock`) answers the blocker, then queues
  `BLOCK_TARGET` for the attacker. When that attacker isn't a legal
  target, the step can't answer, and the nested target question reaches
  the person with an empty list.
- The client lets any offered blocker pair with any incoming attacker,
  because the decision says nothing about which pairs are legal.

## What to build

1. **Engine (seat): legal pairs on the decision.** For each `blocker`
   choice, `can_block: [attacker short ids]` from
   `permanent.canBlock(attackerId, game)` over the incoming attackers.
   The attackers' side is symmetric: `defenders` per attacker (goad,
   "can't attack you") already exists (`board-ui.md` "Attacking at a
   pod"). A blocker whose list is empty is still sent, with
   `can_block: []`, so the client can say why rather than hide it.
2. **Client: only legal pairs.** Tapping a blocker highlights only the
   attackers in its `can_block`. A blocker with none is dimmed, and its
   unlit reason names the cause the engine can give (the attacker's
   evasion keyword, e.g. "can't block Firkraag (flying)"). Derive it the
   way `Unlit` does elsewhere, or say "can't block any attacker" when
   there's no simple reason. If no creature can block anything, the bar
   says so, and No blocks is the one button. Don't answer it silently:
   the engine asks, and the person should see why nothing is offered.
3. **Seat: never strand on an empty follow-up.** If a batch step's
   attacker isn't among the nested target's legal choices, the seat
   cancels that nested question itself, drops the pair, and returns to
   the blockers window with a note. It never renders a target question
   with no options. The same guard belongs on the attack batch's
   defender step.
4. **Menace and "must be blocked by two or more"**: `canBlock` is
   per-pair, so a single blocker on a menace attacker passes (1) and the
   engine refuses it at confirm. Check what the engine does then (a
   message, a re-ask?) and make sure it reads as a reason, not a dead
   end. If simple, add `min_blockers` per attacker to the decision.
5. **Tests.** A harness test: a flyer attacks, the seat has a ground
   creature and a reach creature. The decision's `can_block` lists
   the flyer only for the reach creature. A `blk:` pair of the ground
   creature and the flyer is refused cleanly (no empty target question
   reaches the seat), and the reach block sticks. Also a client test of
   the pairing highlight, if `todo/web-test-runner.md` has landed.
   Otherwise, a Playwright check.

## Bears on

`seat_loop.unassigned_blocks` and its "the engine left it unassigned"
note stay as the backstop for anything (1) can't foresee.
