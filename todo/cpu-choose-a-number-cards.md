# The XMage CPU picks a sensible number on the rest of the "choose a number" cards, one card-level hint each, like Wheel of Misfortune

Follow-on to report `70288e0552` (a CPU chose 787 on Wheel of Misfortune).
The generic fix (`pin/2026-09-22a`, `docs/engine-fork.md` "XMage's CPU:
piles and numbers") stops the absurd numbers: `ComputerPlayer.getAmount`
picks within 3 of the minimum on a range wider than 10, never its own life
or more, and a uniform draw on a range of 10 or less. That is safe, not
good: the CPU doesn't know what the number does. Wheel of Misfortune now
has a hint of its own (`WheelOfMisfortuneEffect.chooseNumberAI`: 0 to keep
a good hand, about 2 to buy a new one; `docs/engine-fork.md`). This file
is the rest of the family.

## The pattern (from Wheel of Misfortune, and XMage's own)

- The hint lives in the card, as an `isComputer()` branch around the
  `getAmount` call: `ChoiceOfDamnations`, `IllicitAuction`,
  `MagesContest`, `PainsReward` and `VolcanoHellion` already do this
  upstream, so the shape is acceptable as a PR to magefree/mage.
  Human seats (`SeatPlayer`) and our LLM pilots aren't `isComputer()`
  and still get the legal range.
- A hint only uses what the CPU can see: the battlefield, graveyards,
  its own hand and library, life totals. It doesn't peek at hidden
  information.
- Test in `Mage.Tests/.../cards/single/<set>/` on
  `CardTestPlayerBaseWithAIHelps`, with `aiPlayPriority(turn, step,
  playerB)` so the opponent is under AI control while the spell
  resolves (`WheelOfMisfortuneTest` is the template). Randomised picks
  get a range assertion.

## The cards, most-played first (EDHREC rank from `cards.sqlite3`)

Found with `grep -rlE '\.getAmount\(' Mage.Sets/src/mage/cards` limited
to wide ranges or "number" in the prompt (378 files call `getAmount`; most
are amounts of mana, damage or counters with their own logic). Sweep the
rest once for a number the CPU chooses with no hint.

| Card | rank | now | a good pick |
|---|---|---|---|
| Talion, the Kindly Lord (1–10, as it enters) | 1661 | uniform 1–10 | the mana value most seen among opponents' spells cast and permanents (their graveyards and battlefields); fall back to 2 or 3 |
| Expel the Interlopers (0–10) | 2769 | uniform 0–10 | the power threshold with the best trade: each candidate 0–10 scored by opposing creatures destroyed minus its own (count, or the AI's permanent evaluator); none worth it → 10 |
| Yusri, Fortune's Flame (1–5 flips) | 6658 | uniform 1–5 | each flip is half a card against 1 expected damage: 2 by default, 1 at low life, 5 only when far ahead on life and holding expensive spells |
| Squee's Revenge (flips) | 9018 | 0–3 | expected cards 2n/2ⁿ peaks at 1–2 (1 card each); 0 wastes the spell. 1 or 2 |
| Sanctum Prelate (as it enters) | 9561 | 0–3 | the noncreature mana value it hurts opponents most with and itself least: the fewest of its own noncreature cards at that value (hand + library), ties → 2 |
| Mage's Contest, Illicit Auction, Pain's Reward, Choice of Damnations, Volcano Hellion | 10727–16238 | card hints upstream | read each once; leave unless one is broken |
| Goblin Game (hide ≥ 1) | 13212 | 1–4 | everyone loses what they hide; fewest also loses half their life. Hide the smallest k that beats a likely 1 (2 or 3) while half its life is more than k; at low life 1 |
| Squall, Gunblade Duelist (as it enters) | 16946 | 0–3 | the power or toughness most common among its own creatures (they're the attackers that trigger it) |
| Void | 23472 | 0–3 | the mana value with the best trade: opposing artifacts and creatures destroyed minus its own, each candidate value seen on the battlefield |
| Menacing Ogre (each player, secret) | 27242 | 0–3 | Wheel-shaped: highest loses that much life. Opponent: 0. Controller: small (2–3) to be highest for the counters, never near its life |
| Scrying Glass (> 0, and a colour) | 28620 | 1–4 | 1, with the colour most seen among that opponent's permanents |
| Expert-Level Safe (1–3), Holochess (0–3) | — | uniform | guessing games: uniform is right, leave |

## Not this

- No change to the generic `getAmount` fallback: with the cards above
  hinted, what it covers is safe by default.
- Not play-strength tuning in general (`AGENTS.md`): the table is the
  choices that read as broken to a player.
- One pin bump for the batch, not one per card (goldens re-record on
  every bump).
