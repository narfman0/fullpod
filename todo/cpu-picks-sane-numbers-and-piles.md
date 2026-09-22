# The XMage CPU picks a number and splits piles like a player: no 787 on Wheel of Misfortune, no 0/5 Fact or Fiction

Two reports from fullpod-dev, matt, 2026-09-22, the same game
(`6dd67818ab0c`, 3-player Commander against two XMage CPU seats, pin
`3ab59c0`):

- `70288e0552` (seq 654): "LOL I cast Wheel of Misfortune and my
  opponent chose 787 as their number. They took 787 dmg and died. My
  other opponent chose 729. I chose 5." Expected: "I did not expect
  anyone to pick a number that high."
- `e0d2b4ae81` (seq 772): "Every time I cast Fact or Fiction my opponent
  splits them into a pile with zero cards and another pile with all 5
  cards." Expected: "The AI should never do that. At the very least just
  split it into one pile of 2 cards and one pile of 3 cards, randomly
  chosen."

## Why (engine, at the pin)

Both are XMage's own AI (`Mage.Player.AI`), not our pilots:

- **Numbers.** `WheelOfMisfortune` asks
  `player.getAmount(0, 1000, …)`, and `ComputerPlayer.getAmount` goes to
  `makeChoiceAmount(…, isManaPay=false)`, which is
  `RandomUtil.nextInt(realMax + 1)`: uniform over 0–1000. The code's own
  TODOs say it: "add good/bad effects support", "remove random logic".
  Every "choose a number" card with a large range does the same
  (Wheel of Misfortune, and anything else built on `getAmount` that
  isn't mana X).
- **Piles.** `RevealAndSeparatePilesEffect.doPiles` has the separating
  player choose pile 1 with `new TargetCard(0, cards.size(), …)` and
  `Outcome.Neutral`. The CPU's `choose(Outcome, Cards, TargetCard, …)`
  picks nothing with a min of 0 and a neutral outcome, so pile 1 is
  empty (seq 771: `pile1: []`, all five in `pile2`). The caster's own
  choice is no better (`ComputerPlayer.choosePile`: `return true;
  // select left pile all the time`, `//TODO: improve this`). This hits
  every card built on the effect (Fact or Fiction, Steam Augury, Epiphany
  at the Drownyard, …).

## What to build (on the fork, `fullpod`, upstream-shaped)

- **Separating piles.** When the AI separates for an opponent, split so
  the opponent's best pile is as small as it can be. The floor is what
  the reporter asked for: never 0/N, and a 2/3 split (or ⌈n/2⌉) of the
  revealed cards, with the highest-value card, by the AI's card
  evaluator if there is one, alone or with the cheapest. When the AI
  separates for itself (`playerWhoSeparates = YOU` variants), an even
  split is fine.
- **Choosing a pile.** `choosePile` takes the pile with more total value
  (count, then mana value, as a first cut) instead of always the left
  one.
- **Numbers.** `getAmount` outside mana X: no uniform draw over the
  whole range. Choose-a-number effects need the card's own knowledge.
  The cheap, safe fix is a small value (for Wheel of Misfortune, a
  number no higher than what the AI can survive: its life minus a
  margin, capped low, so it is not the unique highest), with a per-card
  override where the generic answer is wrong. Look at how upstream
  handles other `getAmount` callers before choosing; a card-level
  `chooseNumber` hint may already exist.
- A test on the fork for each (the seat harness or `Mage.Tests` with a
  `TestComputerPlayer`): the AI never separates 0/N for an opponent, and
  never picks > life on Wheel of Misfortune.
- The usual engine drill (`AGENTS.md`): commit on `fullpod`, push, tag
  `pin/<date>`, bump `engine/mage.pin`. Both are clean upstream PRs to
  magefree/mage as well.

## Not this

- Not our LLM pilots: those choose from the legal list and are not
  involved here. No model spend.
- Not a general CPU-strength pass (`AGENTS.md` model policy). These are
  the two choices that read as broken to a player.
