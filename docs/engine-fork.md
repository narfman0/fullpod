# Engine: our XMage fork — design (as built, 2026-09-16)

`engine/mage` is a gitignored checkout of **github.com/narfman0/mage**, a
plain public fork of `magefree/mage`, branch `fullpod`, pinned by
`engine/mage.pin`. It replaced the mage-bench fork (five JVMs per game:
XMage server, a Swing observer, a bridge JVM per seat, Xvfb) with one JVM
hosting games in-process — the investigation, measurements and the
phased path are `rearch.md`. Conventions (also in `AGENTS.md`): every
change is a commit on `fullpod`, pushed to the fork, the pin bumped and
tagged; no product code lives in the fork.

## What the branch is

```
xmage_1.4.64V1                       upstream release tag, untouched (1.4.61V1 at first; 1.4.62V1 on 2026-10-05, 1.4.63V2 on 2026-11-26, this one on 2026-12-30: engine-refresh.md)
 + Build: Java 21 release and H2 2.4
 + Engine: seeded games (a generator per game), short ids, the game-event and replay-feeder collectors
 + Engine: GameOptions.startingPlayer — a d20 roll-off or a random seat instead of the 103.2 prompt
 + Views: controller on stack cards, lands played on players
 + HumanPlayer: response window that survives a slow client, and a fast one (an answer, a cancel or an abort that lands before the wait is not slept through)
 + Engine: PlayerAction.TRIGGER_AUTO_ORDER_REST — a seat orders the rest of a trigger run itself (the feeder re-arms it on resume)
 + Cards: Zinnia, Valley's Voice and Winter, Cynical Opportunist; a draw re-applies continuous effects (Aminatou, Veil Piercer was ours until 1.4.64 implemented her)
 + AI: separates piles evenly, takes the better pile, names a low number
 + AI: Wheel of Misfortune's hint (0 keeps a good hand, a small number buys a new one), in place of upstream's 0-to-3 range
 + AI: a trigger's target options stay within the target limit, at most 30 simulated
 + Engine: Exile's permanent zone has one key in every process; a board saved under another process's key is re-keyed on read
 + AI: ComputerPlayer6.root (the search tree kept between thinks) is transient, so a saved game does not carry it (serialVersionUID kept)
 + AI: ten "choose a number" cards hint their own pick (Talion to Scrying Glass); Choice of Damnations leaves the caster's choice to the caster
 + AI: By Invitation Only hints its own number too
 + AI: "choose a creature type" counts the tribe the outcome is about; the legend rule keeps the card over a token copy
 + AI: a counter (any bad effect) never targets its own spell; a copy keeps its target rather than take one
 + Engine: the mana a tap triggers (Kinnan, Mana Flare) is counted as available for an any-color source and for a source of several kinds
 + AI: an activation that pays a card, a permanent or life carries the passivity penalty; the root scores the pass first; an X paid in life is bought, not rolled; a leaf is scored with the rest of the stack resolved; its own library running low is a cost; every root action gets a quick look before any subtree is searched
 + Engine: lands pay after a delve, and the sources that just tap pay after a convoke or improvise
 + Mage.Player.Seat                  our module (upstream has no such path)
 + .github/workflows/seat.yml        CI: build the engine modules, run the harness (branch pushes only; a pin tag is the branch tip, its check is on the commit)
```

The engine commits are what is left of mage-bench's engine delta after
two rounds of retiring what only its topology needed (2026-09-17:
+1.8 k lines, from +7.3 k). The number to keep small; seed-on-game is the
one plausibly upstreamable piece.

## Mage.Player.Seat

Our module: the engine as a local service. What it is and how the pieces
fit — `SeatHost`, `GameHost`, `SeatPlayer`, `DecisionRenderer`, `Views`,
the record, the harness — is `engine.md`.

## What could go upstream (investigated 2026-09-17)

Upstream (`magefree/mage`, 313 commits on `master` since our tag) merges
card implementations daily and engine changes from outsiders rarely; it
targets **Java 8** for the engine and client (our production hunks are
Java 8 clean; only our tests use newer syntax). Each of our commits,
sorted against upstream `master` as of today (none of the files below
changed upstream except `GameImpl`, `PlayerImpl`, `GameState`,
`HumanPlayer` and `CardView`, lightly):

| change | verdict | why |
|---|---|---|
| ~~Blockable attackers per blocker~~ | **dropped from the fork 2026-09-17** | the engine's own next question ("Select attacker to block") already lists only the legal attackers; the hint duplicated it one step early and could be misread as whole-declaration legality (menace). Not worth carrying, let alone upstreaming. |
| **Response window opened before the callback fires; a pre-arrived signal is not slept through** (`HumanPlayer.prepareForResponse` / `waitForResponse`, `PlayerResponse.isAnswered`) | **worth a PR, with care** — a real race (an answer landing before `waitForResponse` was stranded until the next prompt); needs the test rewritten to Java 8 and `Mage.Player.Human`'s pom given a test dir, or the test dropped | correctness for every client; upstream saw it only as rare "frozen dialog" reports. Second half (2026-09-28, `pin/2026-09-28d`): the game thread checked for an answer *with a value* before sleeping, so a cancel (`setResponseUUID(null)`, how a seat backs out of an activation) or a rollback's `abort()` that arrived in the gap between the window opening and `response.wait()` was a `notifyAll` nobody heard — the fork CI's "no decision within 120 s" stalls after an undo and when backing out of Terramorphic Expanse, one run in several on the 2-vCPU runner, never locally. `PlayerResponse` now records that an answer arrived at all, and the wait is skipped when one has, or when `abort` is already set. `ResponseWindowTest` holds the gap open and sends each signal into it. |
| **`LinkedHashMap`/`LinkedHashSet` where `HashMap` order leaked into play** (`Exile`, `GameState.lookedAt`, `LookedAt`, `Revealed`, `PlayerImpl` key choices, `Deck` card set) | **PR-ready, small** — 6 one-line swaps | deterministic iteration under a seed; also makes revealed/looked-at lists render in a stable order |
| **`TokenRepository.init` synchronized** (2026-10-04, `pin/2026-10-04a`, #62) | **PR-ready, one word and a test** — Java 8 clean | the lazy fill published the list before it had finished adding to it; harmless to upstream's one table at a time, a `ConcurrentModificationException` for one of N games started together in one JVM |
| ~~H2 open-with-retry, lazy single-card load~~ | **dropped from the fork 2026-09-17** | served several JVMs on one DB file and clients that skipped the scan; neither exists now |
| **Per-game seed** (`GameOptions.gameSeed`, `MatchOptions`, `GameImpl.resolveGameSeed`, seats sorted by name when seeded) and **a generator per game** (`RandomUtil.bindThread`, 2026-09-17) | **reshape first** — upstream has only the JVM-wide `-Dxmage.game.seed`; a per-game seed is a small improvement for their tests, but ours also carries the name-order seating rule; the thread-bound generator is the part that lets their one server replay a game while others run | plausible, needs a conversation on their Discord |
| `controllerId` on `CardView`, `landsPlayed` on `PlayerView`, `GameView.getPlayerName` | generic and tiny | could ride along with another PR |
| **Exile's permanent zone key a constant, healed on read** (`Exile.PERMANENT`, `Exile.readObject`, 2026-09-29) | **PR-ready, small** | a game serialized by one JVM and read by another lost its permanent exile; `save-resume.md` "Snapshots" |
| **`ComputerPlayer6.root` transient** (2026-09-29, [#26](https://github.com/narfman0/fullpod/issues/26)) | **PR-ready, one word** (plus the pinned `serialVersionUID`) | the XMage server's own `saveGame` wrote every CPU's search tree too; upstream's MCTS player already marks its `root` transient; `save-resume.md` "Snapshots" |
| `ShortIdRegistry`, `ServerGameEventLogCollector`, `ReplayFeederCollector`/`ReplayScript`, `gameSeq` | **fork-only** | our record format and resume model |
| Java 21 release / H2 2.4 build | **fork-only** | upstream stays on 8 for the client |
| `Mage.Player.Seat` | **fork-only for now** — a "headless game host" module might interest them as a test/bot harness; ask before writing a PR | our product's seam |
| The DFC-face-as-playable fix | not an engine change — it lives in our renderer; upstream's own GUI relies on the face being marked playable | — |

### Card implementations (2026-09-19)

Four Commander precons were held back by one unimplemented commander each,
and the March of the Machine Commander decks by Ichor Elixir
(`decks.md` "Precons"). Pin `6273b0a` carries them, each with its own card
test in `Mage.Tests`:

| card | what it needed |
|---|---|
| **Ichor Elixir** (MOC) | upstream's since `xmage_1.4.62V1` (2026-10-04). Ours had the card raise the ignore count and asked the roller which planar result to *ignore*; upstream implemented it independently (`6c8260bb1a`) to raise the roll count and ask which single result to *keep*, always prompting, with `FracturedPowerstoneTest`. No resolution passed both tests, so the refresh dropped ours — card hunk, planar-ignore branch, `choosePlanarRollToIgnore`, `IchorElixirTest` — and kept the one unrelated hunk of that commit (the Aminatou draw fix below) as its own commit |
| **Zinnia, Valley's Voice** (BLC) | offspring granted while casting: printed offspring's "when this creature enters" trigger is a sub-ability of the card and is gone once the card leaves the stack, so `OffspringAbility` grew a delayed-trigger path and `GainOffspringAbilityEffect` grants the keyword |
| **Winter, Cynical Opportunist** (DSC) | Nethergoyf's "four or more card types among them" target shape, reused for the end-step ability |
| **Aminatou, Veil Piercer** (DSC) | upstream's since `xmage_1.4.64V1` (2026-12-30). Ours granted miracle to the enchantment cards in hand and, because a zone change clears the abilities continuous effects granted to a card, made a draw re-apply continuous effects before the drew-card event so the miracle watcher saw the grant. Upstream implemented her itself (`1713c0ed85`, "Miracle rework and new cards"): `GainMiracleAbilityAllEffect` grants to the hand alone, and miracle's draw is a replacement effect in place of the watcher, with its own `AminatouVeilPiercerTest` (17 tests, ours had four). The refresh dropped our card, our test and the "hand only" follow-up for upstream's. Two things of ours stay: the set line for Winter, which that commit also carried (now "Duskmourn Commander: Winter, Cynical Opportunist is in the set list"), and `PlayerImpl`'s re-apply after a draw, which upstream's miracle no longer reads (its own note: "no ApplyEffects after move to hand on draw") and whose comment still names the watcher. Upstream's `MiracleTest` and `AminatouVeilPiercerTest` pass with it in; whether anything still needs it is not proven either way, so retiring it is its own engine change with its own goldens run |
| **Ashling, the Limitless** (ECC) | nothing of ours — upstream implemented her after our release tag; the backport dropped itself in the `xmage_1.4.62V1` refresh, which carries her (the `CreateTokenCopyTargetEffect` getter stays) |

Zinnia and Winter are also on upstream-ready branches of our
fork (`upstream/ichor-elixir` and `upstream/aminatou-veil-piercer` stay as
records of the two cards upstream then implemented its own way) —
`upstream/zinnia-valleys-voice`,
`upstream/winter-cynical-opportunist`,
each one card and its test on top of `magefree/master`. Opening them is
not planned (owner decision, 2026-09-20: no engine work for its own
sake — the branches stay as a record, and each card is rebased on every
refresh like the rest of `fullpod`). If that changes, the order would be:
the `LinkedHashMap` swaps → the response window with a Java 8 test → the
cards → then ask about the seed. Every merged one is one fewer commit to
rebase (`engine-refresh.md`).

### XMage's CPU: piles and numbers (2026-09-22)

Two choices by XMage's own AI (`Mage.Player.AI`, the free CPU seats — not
our pilots) read as broken to a player (reports `70288e0552`,
`e0d2b4ae81`), and are fixed in the AI player classes, upstream-shaped:

- **Separating piles.** `RevealAndSeparatePilesEffect` (Fact or Fiction,
  Steam Augury, Epiphany at the Drownyard, …) asks for the first pile with
  a `TargetCardsForPile` (a `TargetCard` with a minimum of zero). The AI
  used to read that minimum as "choose nothing": every split was 0/N.
  `ComputerPlayer` recognises the type and splits by value (2 + mana
  value per card: a card counts for being a card, more for costing more),
  largest first, each card to the lighter pile. That minimises the best
  pile left to an opponent when it separates for one, and maximises the
  worst pile an opponent can leave it when it separates for itself — the
  same split. Five cards of similar cost come out 2/3; a bomb goes with
  the cheapest card. Never 0/N for two or more cards.
- **Choosing a pile.** `choosePile` takes the pile with more value when
  the outcome is good for the chooser and less when it is bad (it used to
  take the left pile always). The effect now tells an opponent who
  chooses for the controller's hand that the outcome is a detriment, so a
  CPU opponent gives you the worse pile.
- **Choosing a number.** `getAmount` (outside mana X, which is
  `announceX`) was a uniform draw over the whole range, so Wheel of
  Misfortune's 0–1000 came out as 787. A wide range (more than ten) now
  gives a number within three of the minimum, and never the AI's own life
  total or more, so a number dealt back as damage or paid as life can't
  kill it. A small range is still a draw over the range. There is no
  per-card knowledge of what the number does; a card where low is wrong
  needs its own hint.
- **Wheel of Misfortune's hint.** The first card with its own hint, an
  `isComputer()` branch in the card, the way `ChoiceOfDamnations` and the
  life-bid cards do it upstream. The damage only hits whoever chose the
  highest number, and 0 is always among the lowest, so a big number is
  all downside: the choice is really "keep my hand" (0: never damaged,
  never wheeled) or "I want seven new cards" (a small number). The CPU
  wants new cards when it cast the Wheel, holds two cards or fewer, or
  holds at most one spell it could cast by next turn (mana value up to
  its lands + 1), and never with fewer than ten cards in its library.
  Then it picks 2 half the time, 1 or 3 otherwise. 2 is the table
  convention: if nobody picks 0, a table of 1s all tie for lowest and
  nobody wheels, and 2 clears them for at most 2 damage. It never picks
  its own life or more, so at 1 life it keeps its hand.
- **The rest of the family** (2026-09-29, [#7](https://github.com/narfman0/fullpod/issues/7)).
  Ten more cards carry a hint of the same shape, found by the cards whose
  `getAmount` is a wide range or a "number" in the prompt, most-played
  first. Each reads only what the CPU can see — the battlefield,
  graveyards, life totals, its own hand and library — never an
  opponent's hand. Where a hint weighs permanents, each counts by its
  mana value (at least 1), so a big threat of the CPU's own outweighs a
  handful of an opponent's tokens.
  - *Talion, the Kindly Lord* (1–10): the mana value most seen among
    its opponents' nonland permanents and graveyard cards; nothing seen,
    2 or 3.
  - *Expel the Interlopers* (0–10): the power threshold with the best
    trade, opposing creatures destroyed less its own; ties to the
    narrower sweep; nothing ahead, 10.
  - *Yusri, Fortune's Flame* (1–5 flips, each half a card against 1
    expected damage): 2; 1 at 10 life or less; 5 only at 20 or more,
    10 ahead of every opponent, holding two spells of mana value 4 or
    more; never more flips than cards in its library.
  - *Squee's Revenge* (0 or more): 1 or 2, where the expected cards
    (2n/2ⁿ) peak; never more than half its library.
  - *Sanctum Prelate* (0 or more): the noncreature mana value its
    opponents have shown most (permanents, graveyards) less its own
    noncreature spells at it (hand and library); ties nearest 2.
  - *Goblin Game* (1 or more): 2 or 3, lowered (to 1 at least) while
    tying for fewest would kill it — 1 at 3 life or less.
  - *Squall, Gunblade Duelist* (0 or more): the power or toughness most
    common among its own creatures (battlefield, Squall, hand), the
    attackers that trigger it; ties to the higher.
  - *Void* (0 or more): the mana value with the best battlefield trade,
    weighed as Expel; nothing ahead, the first of 2, 3, 1, 4, 5, 6 that
    spares its own artifacts and creatures, for the discard half (which
    reads a hidden hand, so it doesn't score).
  - *Menacing Ogre* (0 or more, each player): an opponent 0, so it never
    loses life; the controller 2 or 3 for the counters, at most half its
    life.
  - *Scrying Glass* (1 or more, and a colour): 1 and the colour most
    seen among that opponent's permanents; nothing coloured, the CPU's
    own choices.
  - *By Invitation Only* (0–13, each player sacrifices that many
    creatures; 2026-10-01, [#38](https://github.com/narfman0/fullpod/issues/38),
    `pin/2026-10-01a`): each player picks their own, so a number n costs
    each player their n least valuable creatures, weighed as Expel; the
    number with the most opposing loss less its own; ties to the
    smaller; nothing ahead, 0.

  The five upstream hints were read once. Choice of Damnations asked
  `targetPlayer.isComputer()` for the caster's life-or-sacrifice choice
  as well as the target's number, so a person casting it at a CPU never
  got to choose; it asks `controller.isComputer()` for that one now.
  Illicit Auction, Mage's Contest, Pain's Reward and Volcano Hellion are
  bounded by life and stay. The guessing games (Expert-Level Safe,
  Holochess) stay a uniform draw, which is right for them. The sweep also
  turned up By Invitation Only, which had no hint and took the generic
  0–3; it has one now (above).

Tests: `Mage.Tests` `AI/basic/PilesAndNumbersAITest` (the AI under test,
non-strict choices) and `cards/single/cmr/WheelOfMisfortuneTest` (the
opponent under AI control through the step the Wheel resolves in,
`aiPlayStep`; without the hint all six fail on life and hand counts).
The rest of the family has one class per card in `cards/single/<set>/`
(`TalionTheKindlyLordTest`, `ExpelTheInterlopersTest`,
`YusriFortunesFlameTest`, `SqueesRevengeTest`, `SanctumPrelateTest`,
`GoblinGameTest`, `SquallGunbladeDuelistTest`, `VoidTest`,
`MenacingOgreTest`, `ScryingGlassTest`, `ChoiceOfDamnationsTest`,
`vow/ByInvitationOnlyTest`), the
CPU seat under `aiPlayStep` while the card resolves (a CPU caster casts
by command first); a randomised pick gets a range assertion, coin flips
are set with `setFlipCoinResult` where the count is the point, and a
library of uncastable cards keeps the CPU from playing what it draws.

**Upstream.** The Wheel commit was upstream PR magefree/mage#16356 (issue
#16355), carried as the PR's own commit (`pin/2026-09-22d`, replacing the
first cut `130c644`, which is `pin/2026-09-22c`) so that a release which
merged it would drop it from the fork by patch id. The maintainers closed
the PR unmerged on 2026-11-25 for a simpler fix of their own
(`e7b40119b2`, in `xmage_1.4.64V1`): a CPU's range is 0 to
min(3, life − 1), a uniform draw. That stops the lethal pick, which was
the report. It does not keep a good hand, and it wheels a library too
thin to draw seven from. So the 1.4.64 refresh (`engine-refresh.md`) kept
the hint in place of that line, as a fork commit under its own name
("Wheel of Misfortune: the AI keeps a good hand with 0 and buys a new one
with a small number"), and `WheelOfMisfortuneTest` holds both sets of
tests: upstream's two and the hint's six. Dropping the commit for
upstream's range is the owner's call: one commit fewer to rebase, for a
CPU that names 1 to 3 three times in four whatever it holds.
The piles and numbers commit is not upstream; branch
`upstream/cpu-piles-and-numbers` holds it if the owner opens that one.

### XMage's CPU: a trigger's target options (2026-09-24)

The out-of-heap behind report `fa5cec13dd` (`engine.md` "What a think
holds"): a CPU simulating a triggered ability copies the whole game once
per target option, all at once. Two fixes, upstream-shaped, in the AI
path only (`getTargetOptions` and the simulated player are used by
nothing else):

- **`TargetOptimization.optimizePossibleTargets`** kept one target from
  every group of alike targets, even when there were more groups than
  its limit after the loose regrouping — the comment says "choose random
  targets within limit", the code didn't. With more groups than the
  limit it now takes a target from random groups up to the limit; with
  fewer, nothing changes (the same draws in the same order).
- **`SimulatedPlayer2.triggerAbility`** simulates at most 30 of a
  trigger's options (`AI_MAX_TRIGGER_OPTIONS_TO_SIMULATE`), evenly spread
  through the list, and stops adding them once its thread is interrupted
  (a think that ran out of time). A trigger with 30 options or fewer is
  simulated as before. Even within the limit, "any number of targets"
  over eighteen targets is ~4,000 combinations.

Tests: `Mage.Tests` `AI/basic/TriggerOptionsMemoryAITest` (a big board,
90-card libraries: Inferno Titan's options, and the AI casting Inferno
Titan and Deepglow Skate; before, 5,456 options and a 1 GB heap run out
in both casts; the Deepglow cast runs out with the grouping fix alone,
without the cap). The rest of `AI/**` passes unchanged (144 run, 22
skipped upstream). Not upstream yet; it would go as one PR with the test.

### XMage's CPU: an action that changes nothing, and a helpful Aura (2026-09-30)

Two more choices that read as broken (reports `078b7f4b49` and
`f8f425be73`, [#41](https://github.com/narfman0/fullpod/issues/41) and
[#40](https://github.com/narfman0/fullpod/issues/40)), fixed in the AI
classes, upstream-shaped, with the seat's own backstop:

- **An action that leaves the board as it found it is not an option.**
  Seeker of Skybreak ({T}: Untap target creature) targeting itself
  resolves to the board it started from, so it scored the same as
  passing, and `ComputerPlayer6` takes `PASSIVITY_PENALTY` (5) off a pass
  at the root: the no-op won, at every priority of an opponent's turn —
  2,340 activations over 18 minutes, one fresh think each (the
  repeated-action check looks only within one think's tree). Now when a
  node's ability has resolved, `addActions` compares the board
  (`boardValue`: every permanent's value, sorted, with life, hands,
  graveyards, library sizes, exile and the stack) with its parent's, and
  a match is `NO_OP_SCORE`, which `simulatePriority` and `minimaxAB`
  skip — in response to an opponent's spell too, where the stack is not
  empty afterwards but the same (the harness caught that one). Only an activated ability can be a no-op (a spell at
  least leaves the hand); a trigger node never is.
- **The seat's loop guard** (`SeatCpu`, the seat module): an act that
  repeats the same abilities with the same targets at the same board
  (`GameState.getValue(true, game)`) for the fourth time in one turn and
  step becomes a pass, recorded as a `cpu_loop_break` perf record. The
  search no longer produces the Seeker's loop; this is for the cycles it
  can't see (two permanents untapping each other).
- **A helpful Aura is never cast on an opponent's permanent.** The
  simulation's `optimizeOptions` already keeps only the caster's own
  permanents as targets when every effect is good (Utopia Sprawl's attach
  is `AddAbility`). But `simulateOptions` then added an ability whose
  options had all been removed *bare*, with no target, and casting it
  asked `ComputerPlayer.chooseTarget`, whose required-target fallback
  takes an opponent's permanent when the caster has none — Utopia Sprawl
  on the player's Forest, ramping them, the turn after the CPU destroyed
  its own Forest with Beast Within. A bare ability is now added only when
  it had no options to begin with; one whose targets were all filtered
  away is not an option this think. (Beast Within on its own land is the
  evaluator's taste — a 3/3 for a Forest — and unchanged.)

Tests: `Mage.Tests` `AI/basic/NoOpActionAITest` (a Seeker and nothing
else on an opponent's main phase: the step ends — a CPU that still loops
hangs the run, which `-Dsurefire.timeout` bounds — and the Seeker is never
activated) and `AI/basic/AuraTargetsAITest` (Utopia Sprawl with no Forest
of its own stays in hand; with its own, goes on its own); the seat
harness `CpuPerfTest` plays a CPU with a Seeker to turn 6 with no
self-untap and nothing for the loop guard to break, and pins the guard's
counting. Not upstream yet; the search and Aura changes would go as one
PR with their tests.

### XMage's CPU: a creature type, and the legend rule (2026-10-20)

Two more choices that read as broken (reports `bd8cb9a59f` and
`5d394d8051`, [#87](https://github.com/narfman0/fullpod/issues/87) and
[#86](https://github.com/narfman0/fullpod/issues/86)), both from one
Commander game on `fullpod-dev`, fixed in the AI classes, upstream-shaped:

- **"Choose a creature type" picks the tribe the outcome is about.**
  `ChoiceCreatureType` offers its types as keys (`withItem`, key mode);
  `ComputerPlayer.chooseCreatureType` looked for them in the string
  choices, which are empty in key mode, never found one, and `choose`
  fell through to `setRandomChoice` — one of about 280 types. A Sliver
  deck named Juggernaut for Titan of Littjara with two Slivers out. The
  method now reads and answers by key (by string for a caller still in
  string mode), recognises the choice by its class as well as its
  message, and scores every offered type: for a good outcome (Titan's
  draw, Icon of Ancestry's anthem, Cavern of Souls, Kindred Discovery)
  its own creatures count, 3 on the battlefield, 2 in hand, 1 in the
  library; for a bad one (Engineered Plague, Pack's Disdain, Peer
  Pressure) opponents' battlefield creatures count 3 and their graveyard
  1, less 3 for each of its own of that type. Changelings are every type
  and don't vote. Ties go to the first name, so every simulation of a
  board picks the same type; with nothing to count it is still random.
  This is every card built on `ChooseCreatureTypeEffect` or
  `ChoiceCreatureType` (about 45), all of which had been a coin flip.
- **The legend rule keeps the card, not a token copy.** The rule asks the
  controller which to keep (`GameImpl`, `Outcome.Benefit`); the AI takes
  the most valuable by `PossibleTargetsComparator.ANY_MOST_VALUABLE_FIRST`,
  whose score never looks at whether a permanent is a token, so a copy
  tied with its card and the pick fell to name, then random id. Flamerush
  Rider's copy of Tahngarth stayed and the card went to the graveyard; the
  copy was exiled at end of combat. A card now sorts before a token of the
  same score (`BY_CARD_BEFORE_TOKEN`, between the score and the name), so
  every keep-the-best choice between a card and its copy — the legend
  rule, Kiki-Jiki, Helm of the Host, Cackling Counterpart — keeps the
  card, and every bad-outcome choice (sacrifice, destroy your own) gives
  up the token first. A token that scores higher (a copy with counters or
  an Aura) still wins.

Tests: `Mage.Tests` `AI/basic/CreatureTypeAndLegendAITest` (Titan of
Littjara with two Slivers out, a Bear in hand and an opponent's Goblins
names Sliver; Icon of Ancestry with two Elves and a Bear in hand names Elf;
Engineered Plague against two Goblins and an Elf, with two Elves of its
own, names Goblin; three Cackling Counterparts on Isamaru leave the card,
not a copy, a check a coin flip passes one time in eight). Before the fix
the three type tests fail on a random type and the legend test keeps a
token. Not upstream yet; it would go as one PR with the test.

### XMage's CPU: countering its own spell (2026-11-02)

Report `1b94d9aed2` ([#88](https://github.com/narfman0/fullpod/issues/88)):
in a pod the CPU cast Delay at an opponent's Elder Gargaroth, then
Flusterstorm at its own Delay, and both storm copies retargeted onto its
own Flusterstorms. Two paths in the AI classes, fixed upstream-shaped:

- **The simulation never offers a bad effect aimed at its own spell.**
  `SimulatedPlayer2.optimizeOptions` drops, for an ability whose effects
  are all bad, a single-target option on the caster's own permanent or
  the caster itself — and now one on a spell or ability on the stack the
  caster controls (a spell is not a permanent, so Flusterstorm → Delay
  had survived). The evaluator scores only the first opponent in a pod
  ("TODO: add multi opponents support"), so letting another opponent's
  creature resolve cost nothing there and the Treasure from Vraska's
  trigger made the self-counter score best; that is unchanged, and this
  filter is what stops the play.
- **The bad-target fallback never takes its own spell.**
  `ComputerPlayer.makeChoice` fills a required target from the caster's
  own objects when no opponent's is legal ("choose as low as possible");
  for a bad outcome it now skips a stack object the caster controls. A
  storm or "copy, may choose new targets" copy whose only other
  candidates are its own spells then makes no choice, and
  `StackObjectImpl.chooseNewTarget` resets it to the original target
  (rule 706.10c lets it stay) — Flusterstorm's copies keep Delay. A spell
  cast with only its own spells to target has no target and is not cast.
  A triggered ability is exempt: a mandatory trigger with a legal target
  must take one, even the caster's own spell.

Tests: `Mage.Tests` `AI/basic/CounterOwnSpellAITest` (four players: with
Delay on the stack at an opponent's Elder Gargaroth and a Young
Pyromancer to make a token, the CPU keeps Flusterstorm in hand; a
Flusterstorm cast at its own Delay after two spells makes two copies,
and each keeps Delay). Before the fix both fail the way the report
reads. Not upstream yet; it would go as one PR with the test.

### Available mana: what a tap triggers (2026-11-25)

Report `160b53aac6` ([#92](https://github.com/narfman0/fullpod/issues/92)):
with Kinnan, Bonder Prodigy out and an untapped Sylvan Caryatid, Simic
Signet read `needs {2}, you can make {Any}`, every card in hand was
unlit, and the server passed the turn as an empty window
(`game-runtime.md` "Smart stops"). XMage does simulate tap-for-mana
triggers when it counts available mana: `ManaOptions` fires the
`TappedForManaEvent` for each source, and a triggered mana ability
resolving in the check-playable state reports its net mana to the player
(`ManaEffect.apply` → `addAvailableTriggeredMana`) instead of making any.
Two defects in that path, both in core files, both the smallest change
that is right:

- **The bonus of an any-color source was nothing.**
  `AddManaOfAnyTypeProducedEffect.getNetMana` ("add one mana of any type
  that permanent/land produced": Kinnan, Mana Flare, Zendikar Resurgent,
  Vorinclex, Mirari's Wake, Heartbeat of Spring, Dictate of Karametra and
  nine more) listed a bonus for each of W, U, B, R, G and colorless in
  the produced mana and had no case for "any", which is what an any-color
  source's net mana is before a color is chosen. It now answers any-color
  with any-color. Real tapping was never affected: the event then carries
  the color chosen.
- **The bonus of a source of several kinds was never read, and went to
  the next source.** A lone mana ability whose net mana is several
  alternatives (Fellwar Stone, Reflecting Pool, Exotic Orchard, a
  commander-identity source) goes through `ManaOptions.addManaVariation`,
  which fired the tap event once per alternative per existing option and
  never collected what the triggers reported — so the bonus was missing
  for that source, and the reports stayed on the player until the next
  source's count picked them up as its own (Fellwar Stone and an Elvish
  Mystic under Kinnan counted as five or more). It now fires once per
  alternative and adds that alternative's triggered mana to it, as the
  several-abilities path beside it already did.

Conditional mana and a `{C}`-or-color source need nothing more: each
alternative arrives as its own concrete mana, and a conditional any-color
is "any" like the rest (the bonus itself carries no restriction, as the
rules have it).

Tests: `Mage.Tests` `cards/mana/AddManaOfAnyTypeProducedTest` — Kinnan
and a Caryatid, and Mana Flare and a City of Brass, each make Simic
Signet playable and cast it; an Elvish Mystic under Kinnan is still
`{G}{G}` and no blue; Fellwar Stone over a Forest and an Island is two
mana of one kind (a `{2}` and a `{1}{U}` spell playable, a three-drop
not), and with an Elvish Mystic beside it four mana, not five. Without
the fixes the four playability tests fail ("Must have playable ability,
but not found: Cast Simic Signet"; "Must not have playable ability, but
found: Cast Durkwood Boars"). The seat harness `TriggeredManaPlayableTest`
is the report's board: the main-phase window lists Simic Signet as a cast
choice with no `not_playable`.

**Upstream.** `magefree/mage` `master` and `xmage_1.4.63V2` carry both
defects unchanged (read 2026-11-25), so a refresh keeps the commit.
`xmage_1.4.64V1` still carries both (read 2026-12-30); it added a skip
for a source that makes no mana to the same loop of `addManaVariation`
(`7a67a2c429`), and the fork's hunk now sits behind that skip. It is
Java 8 clean and would go as one PR with the test.

### The seat: looks and refused targets (2026-11-25)

Two changes in `Mage.Player.Seat` only, so nothing for a refresh to
conflict on and nothing upstream has a place for: the seat keeps its own
copy of every look and its results carry it as `looked_at`
([#93](https://github.com/narfman0/fullpod/issues/93), `engine.md` "What
a seat looked at"), and the re-ask after a target a rule-modifying effect
refused carries the engine's reason as `note`
([#94](https://github.com/narfman0/fullpod/issues/94), `engine.md` "A
refused target says why"). The second was first sized as a core change —
a hook where `ContinuousEffects.preventedByRuleModification` writes its
line — and is done without one: the seat asks the same check silently and
reads the line off the game log it already listens to.

### The seat: a dungeon's rooms (2026-12-04)

`Mage.Player.Seat` only ([#101](https://github.com/narfman0/fullpod/issues/101),
`board-ui.md` "Emblems and dungeons"). `Dungeon.getRules` marks the room
you are in and the rooms you can go to with `ICON_DUNGEON_ROOM_CURRENT` /
`_NEXT` *inside* the rules, not after a `<hintstart/>` line, so the
markers reached the board as rule text and no `room_current` hint was
made. `Fmt.splitRules` takes a marker off any rule and makes the room's
name a `room_current` / `room_next` hint. Venture's fork
(`DungeonRoom.chooseNextRoom`) asks "Choose which room to go to in" with
"dungeon: Undercity [3fa]" as the second line — no object goes by that
name, so `source` had no id — and two bare room names as the buttons.
When both buttons name rooms of the seat's dungeon, the seat says
"Choose which room of Undercity to go to", makes the dungeon the
`source` with its command-zone id, and puts each room's text on its
button as `yes_detail` / `no_detail`. Done in the seat rather than in
`DungeonRoom`, so a refresh has nothing to conflict on; the test is
`CommandZoneObjectsTest.aDungeonSaysItsRooms` (take the initiative,
venture twice, read the board and the fork).

### The seat: face-down cards it may look at (2026-12-04)

`Mage.Player.Seat` only ([#102](https://github.com/narfman0/fullpod/issues/102),
`board-ui.md` "Face-down cards"). XMage's views name a face-down card
only for its owner (`CardUtil.canShowAsControlled` is
`getControllerOrOwnerId`, and an exiled card's is its owner), and "you
may look at it" (Arvinox, the Mind Flail; Gonti; Hideaway; foretell) is a
continuous `LOOK_AT_FACE_DOWN` permission the desktop client asks about
when the card is clicked (`Player.lookAtFaceDownCard`). So the seat that
controlled Arvinox read the cards it took as a bare "Face Down" in each
opponent's exile, with no way to learn what they were. `viewFor` now
asks the permission for every face-down card in exile the seat does not
own (`DecisionRenderer.showLooks`) and builds the ones it passes as
shown: the board and the cast option, which takes its name from the
same view, say "Face Down: <name>". And a card castable from another
seat's graveyard or exile is lit there (`playable`); the plays were
always the viewer's, but only its own zones were checked. The test is
`FaceDownLookTest`: Arvinox takes a Grizzly Bears off the bottom of the
opponent's library; the seat's board names it and lights it in the
opponent's exile, the cast option is "Face Down: Grizzly Bears" from
exile, and four Mountains cast it. Without the change the board says
"Face Down"; without the `playable` half the card is unlit.

The known limit, unchanged: the owner's own view still names the card
(the engine's rule above), though Arvinox's owner may not look. Hiding
it would mean asking the permission for the owner too, and every
face-down exile that lets its owner look without one would go dark.

### XMage's CPU: paying a card for nothing (2026-12-04)

Report `273dc80986` ([#103](https://github.com/narfman0/fullpod/issues/103)):
the CPU discarded its whole hand to Prognostic Sphinx ("Discard a card:
hexproof until end of turn. Tap it.") with nothing aimed at it. The
search's scores: a hand card is 5 (`HAND_CARD_SCORE`), hexproof on a
3-power creature 4, and `ComputerPlayer6` takes `PASSIVITY_PENALTY` (5)
off a pass at the root. With the Sphinx already tapped (attacked, or
unable to attack or block anyway, so the activation's tap costs nothing
in the evaluator) the first discard scored −1 against the pass's −5 and
won outright; every later one, hexproof already there, tied with the pass
at −5, and the root breaks a tie with a coin flip. `isNoOp` does not see
it: the first activation does change the board.

The fix is in the root's choice. The passivity penalty nudges the CPU to
act rather than wait, and must not buy an activation whose cost is a
real resource: an activated ability with a discard, sacrifice, pay-life
or exile-from-hand cost (`paysAResource`; cycling's discard is its own
cost class and draws a card, so is not one) now carries the same
penalty as a pass and never wins a tie against an action that pays no
resource. It is chosen only when what it buys is worth more than what it
costs. Untapped and able to attack, the Sphinx's own tap already cost
the activation 30–230, so the bug needed a tapped or summoning-sick
Sphinx; the issue's reading (a card scoring exactly the penalty) was
the second half of it.

Tests: `Mage.Tests` `AI/basic/CostOnlyActionAITest` (the Sphinx attacks,
and in the second main, tapped, with five uncastable cards in hand, the
CPU keeps all five — before the fix it discards at least one every run;
with a Doom Blade on the stack aimed at it, the CPU discards for
hexproof and the Sphinx lives, before and after). The rest of `AI/**`
passes (156 run, 22 skipped upstream) and no golden game changes. Not
upstream yet; it would go as one PR with the test.

### XMage's CPU: a search cut short, and the pass (2026-12-04)

Report `569fc17b31` ([#104](https://github.com/narfman0/fullpod/issues/104)):
in a four-player pod at turn 25 the CPU paid Spellskite's {U/P} with 2
life again and again, from 27 life to 3. Each payment "retargeted" one of
its own Syr Konrad triggers, which have no targets, so the ability
resolved to "Target not changed". The issue suspected that the simulation
did not pay the life. It does: the Sim Prio log shows the activation at
−400. The cause is in the root's loop in `ComputerPlayer6.simulatePriority`.
The loop stops when the search passes its node budget
(`MAX_SIMULATED_NODES_PER_CALC`, 5000) or the think times out, and plays
the best action scored so far. `optimize` sorts the pass last. On a big
board with a stack to resolve, the first action's subtree can use the
whole budget. The loop then stops before the pass has a score, and the
first action wins whatever its own score was. Spellskite was first, at
every priority.

The root now scores the pass first (`scorePassFirst`), so every action
has to beat a scored pass. With an empty stack the pass is a leaf and
costs one node, so the usual main-phase choices keep almost the whole
budget. With a stack, the pass is the baseline that every response must
beat. The deeper levels are unchanged. The trade-off: on a board so big
that the pass's own subtree uses the budget, it passed instead of playing
an action it never compared with passing. Since #139 every root action gets
a quick look first ("a quick look at every response", below).

Tests: `Mage.Tests` `AI/basic/SearchCutPassAITest`. A small node budget
(`setMaxNodes`, for tests only) stands in for the big board. A creature
dies and the CPU's own Konrad trigger is on the stack, with the CPU at 40
life. Before the fix, the CPU ended at 36 (budget 8) and at 0 (budget
2). After the fix it stays at 40 and the trigger deals its damage. With
the full budget the CPU passes, before and after. Spellskite still takes
a Lightning Bolt aimed at the CPU's Grizzly Bears. The rest of `AI/**`
passes (159 run, 22 skipped upstream), and no golden game changes. Not
upstream yet.

### XMage's CPU: an X paid in life (2026-12-07)

Report `4bcbaf140f` ([#105](https://github.com/narfman0/fullpod/issues/105)):
at 31 life the CPU cast Toxic Deluge with X = 28 to kill a board whose
biggest creature was 6/6. A non-mana X ("pay X life", "tap X", "sacrifice
X") reaches `ComputerPlayer.makeChoiceAmount` through `announceX` with
`isManaPay == false`. There it is a uniform draw over the whole range,
0..life for a life X. The "Choosing a number" bound above sits on
`getAmount` only, so it never covered this path. The search had the same
gap: `SimulatedPlayer2.addVariableXOptions` enumerates only a mana X, so
the simulated cast drew its own X and the real cast drew another. The
search judged the cast at one price and the game charged a different one.

- **Toxic Deluge's hint.** The card's cost is a `PayVariableLifeCost` with
  an `isComputer()` branch in `announceXValue`, the same pattern as Wheel
  of Misfortune. The CPU spends at most half its life. Within that, X is
  the highest toughness among its opponents' creatures, so it kills every
  creature of theirs it can afford to kill and pays nothing extra. The same
  board always gives the same X, so the simulated cast and the real cast
  pay the same. The search then decides whether the cast is worth that
  price, counting the CPU's own creatures that die too.
- **Any other life X.** With no hint, a life X (an unpaid
  `PayVariableLifeCost` on the source) is still a draw, but over 0..half
  its life rather than 0..life. It can still differ from the X the search
  simulated. Other non-mana X costs and the mana X are unchanged. A card
  where the number matters needs its own hint.

Tests: `Mage.Tests` `AI/basic/LifeXAITest`. The opponent has a 6/4, a 2/2,
a 4/4 and a 6/5, and the CPU has a 3/3. At 31 life the CPU casts with X = 5
and ends at 26, with the opponent's board empty. At 8 life it pays 4, and
only the 6/5 survives. Before the fix, three runs each failed: one paid
14 life, and others did not cast or killed the wrong creatures. After the
fix, three runs in a row pass. The rest of `AI/**` passes (161 run, 22
skipped upstream), and so do the existing pay-X-life card tests. Not
upstream yet.

### XMage's CPU: the stack at the horizon (2026-12-11)

Report `84b81cfc82` ([#107](https://github.com/narfman0/fullpod/issues/107)):
with nothing aimed at it, the CPU discarded three cards to Nezahal, Primal
Tide ("Discard three cards: exile it, return it at the next end step") in
response to an opponent's creature spell, then three more with its own
first activation still on the stack, while the opponent's Waste Not made
a Zombie or drew a card for each discard. The think was a full search
(81 nodes, not timed out), so neither #103's penalty nor #104's pass-first
was involved. The cause is the search's horizon. A ply of
`ComputerPlayer6`'s search is one priority decision, and each stack
object costs a ply to resolve, so a leaf at depth 0 could still have
objects on the stack, and it was scored as it stood. Passing resolved
the creature spell, or the CPU's own exile, inside the horizon. The
activation put its own Waste Not triggers on top, those used the plies,
and the leaf was scored with the spell (or the exile) still unresolved,
so it looked better than the pass.

A leaf is now scored as "what happens if nobody does anything more"
(`scoreLeaf`): on a copy of the game, the rest of the stack resolves with
every player passing, with no new actions and no branching, and that
position is scored. What the CPU adds to the stack can no longer hide
what lies under it, and this holds for any cost (life, a sacrifice), not
only a discard. The bounds: at most 20 objects per leaf, each resolution
counts as a search node, a timed-out think stops resolving, and a trigger
that needs a choice (target or option) is dropped there, as it already
was at the horizon.

Tests: `Mage.Tests` `AI/basic/StackHorizonAITest`. The CPU has Nezahal
and six uncastable cards, and the opponent has Waste Not. When the
opponent casts Grizzly Bears, the CPU keeps all six cards (before the
fix: 0). With the CPU's first activation already on the stack, there is
no second one (before: 0 cards left). When the opponent casts Murder on
Nezahal, the CPU activates once and Nezahal is in exile (before: it
activated twice, leaving one card). The rest of `AI/**` passes (165 run,
22 skipped upstream), the seat harness passes, and no golden game
changes. Not upstream yet.

### XMage's CPU: a quick look at every response (2026-12-31)

Report `67fd648106` ([#139](https://github.com/narfman0/fullpod/issues/139)):
in a four-player pod at turn 37 an opponent held the CPU's Avacyn, Angel
of Hope and cast Beast Within on the CPU's untapped Homeward Path ("{T}:
each player gains control of all creatures they own"). The CPU passed at
every priority and lost both. Its thinks there were 69 permanents, and all
three hit the 2 s cap. With the full budget the CPU activates the Path. Cut
short, it passed. This is the trade-off #104 named ("a search cut short,
and the pass", above): the root scored the pass first, the pass's own
subtree used the whole think, and the activation was never weighed.

The root now takes a quick look at every action before it searches any
subtree (`quickLooks`). Each action is taken on a copy of the game and
scored as a leaf (`scoreLeaf`: the stack resolves with everyone passing).
An action that pays a resource (`paysAResource`) carries the passivity
penalty here too. The search then runs the pass first and the other
actions best look first. If the search is cut short (node budget or
timeout), the CPU plays the best action it searched, unless an action it
never reached looked strictly better than every action it did search.
A deep score knows more than a quick look, so a look only beats other
looks. Before anything is searched, the choice is the best look, with the
pass winning a tie. `installRootChoice` puts this choice on the root
before each action is searched, because a timed-out think is read the
moment it times out. A response that looks no better than passing is
never played unsearched. A tie in deep score at the root goes to the
better look, and only equal looks flip a coin. Ordered best look first,
the coin flips would have favoured the last action, which is now the worst
look. The cost is one game copy per root action, plus a stack resolution
when the stack is not empty.

Tests: `Mage.Tests` `AI/basic/ShallowFirstAITest`. The opponent casts Mind
Control on the CPU's Serra Angel, then Stone Rain on its Homeward Path.
With a node budget of 4, the CPU now activates the Path and ends with the
Angel. Before the fix it passed and lost it. With the full budget it
activates, both before and after the fix. With no creature to take back
(Stone Rain on a Plains), the Path stays untapped with either budget. The
rest of `AI/**` passes (187 run, 23 skipped upstream).
`SimulationPerformanceAITest.test_Simple_ShortGame` was flaky before the
fix: it failed 2 of 4 runs, because on a deep-score tie a coin flip could
send the Bolt at a face instead of a Bear. With the fix it passed 5 of 5
runs. Not upstream yet.

### Special payments in any order (2026-12-11)

Report `3fc82a6952` ([#106](https://github.com/narfman0/fullpod/issues/106)):
a person cast Murderous Cut ({4}{B}, delve) with four Swamps, chose Delve
first, exiled one card, and the prompt for {3}{B} no longer offered the
Swamps: Cancel was the only exit. Upstream, `DelveEffect`, `ConvokeEffect`
and improvise set the spell's mana-ability step to `AFTER`, and
`ActivatedManaAbilityImpl.canActivate` then refused every mana ability.
Paying a cost is in any order (CR 601.2h), and the special payments are
part of it, so that rule forbade legal play; XMage's own client has the
same trap, and the seat only labelled it.

`pin/2026-12-11b`: delve no longer moves the step, since a card it exiles
can't also be used by a mana ability, so tapping lands after it is the
same as tapping them first. After convoke or improvise, `canActivate`
refuses only the mana abilities with a cost beyond tapping their own
source and paying life (no mana cost, no sacrifice, no other permanent
tapped). A land, or a mana creature the convoke left untapped, could have
been tapped first with the same result, so it still pays. A Signet or an
Eldrazi Scion could spend what the convoke just tapped, so it does not:
that is upstream's reason for the rule (magefree #768), and its
`test_Other_CantUseConvokeBeforeManaAbilities` still passes.
`AlternateManaPaymentAbility.limitsManaAbilities` (default: the `AFTER`
step; delve overrides it to false) says which payments leave that limit.
`HumanPlayer`'s click-time message now fires only when a clicked source
has no usable ability for that reason. The seat's mana prompt drops the
old "Tap sources first" `note`. While Convoke or Improvise is on offer,
it says what is left instead ("Once Convoke is used, only sources that
just tap can pay the rest (no Signets or sacrifices)."). A prompt with
only Delve has no note.

Tests: `Mage.Tests` `DelveTest.test_PlayDelve_Manual_DelveBeforeLands`
(Murderous Cut, two cards delved, then three Swamps) and
`ConvokeTest.test_Other_LandsPayAfterConvoke` (Stoke the Flames, two
creatures convoked, then two Mountains). Both failed before the fix ("Can't
use choice in play mana") and pass after it. Seat harness
`SpecialManaActionTest.delveBeforeLands` is the reported cast through the
seat, and `convokeBeforeLands` is Siege Wurm, all four Bears convoked,
then three Forests from the same prompt. Before the fix the Forests were
gone from it. The existing sources-first test checks the new note. Not
upstream yet.

### XMage's CPU: drawing itself out (2026-12-31)

Report `cee21e5d91` ([#137](https://github.com/narfman0/fullpod/issues/137)):
a CPU seat with Thrasios, Triton Hero ("{4}: Scry 1, then reveal the top
card of your library. If it's a land card, put it onto the battlefield
tapped. Otherwise, draw a card.") went from 42 library cards to 0 over two
turns, much of it at instant speed with a dozen cards in hand. It then
lost to a draw. `GameStateEvaluator2` gave the library no value, so an
optional draw scored a hand card (`HAND_CARD_SCORE`, 5) whatever the
library held. Losing to an empty library happens at the CPU's next draw,
which the search's horizon never reaches. What the activation cost was
its mana. A tapped land scores −20 and a tapped non-land source only −2,
so with mana rocks paying, four mana cost less than the pass's
`PASSIVITY_PENALTY` (5), and the draw won at every priority. Paid with
lands, it loses to the pass.

The evaluator now scores the player's **own** library. From
`LOW_LIBRARY_CARDS` (3) up it scores 0. Below that, each missing card
costs `LOW_LIBRARY_CARD_SCORE` (1000, about a life point at low life),
and an empty library costs `EMPTY_LIBRARY_SCORE` (−20000), close to a
lost game (`getLibraryScore`). An optional draw from Thrasios,
Sunbird's Invocation, a "may draw" trigger or Howling Mine stops with
three cards left. A play worth more than that (a land onto the
battlefield is about 425, a creature more) still loses to the penalty
below three cards. Forced draws cost every line the same, so they change
nothing. The opponents' libraries are not scored, so milling them is
unchanged. The limit: once the library is already empty the score is the
same with or without the activation, so the CPU may still spend rock mana
on a Thrasios scry that does nothing, at −2 a rock against the pass's −5.
That is the general cheap-rock-tap gap, not this one.

Tests: `Mage.Tests` `AI/basic/LibraryRunOutAITest`. The CPU has Thrasios,
ten Sol Rings (five activations) and a library of Divinations, on its own
first main phase. From 5 cards it stops at 3 (before the fix: 0). From 1
card it does not activate (before: 0). From 20 it draws five, before and
after. The rest of `AI/**` passes (182 run, 23 skipped upstream), the
seat harness passes, and no golden game changes. Not upstream yet.

## Building

`make engine` (= `engine/setup-engine.sh`): clone at the pin over SSH
(`git@github.com:narfman0/mage.git`, like the product repo — the clone
pushes back, and an HTTPS remote stalls on a credential prompt),
`--filter=blob:none`
(200 MB), `mvn install -pl Mage.Player.Seat -am`
into the engine's own Maven repo (`~/.m2-fullpod-engine`, `FULLPOD_SEAT_M2`)
so another XMage build on the box with the same `org.mage:*:1.4.61`
coordinates is never clobbered, the runtime classpath
(`Mage.Player.Seat/target/classpath.txt`), and the card DB
(`python -m fullpod_server.prewarm` = `SeatHost --scan-only`). The app
starts the JVM itself (`seat_engine.py`); reactor jars on the classpath
are swapped for `target/classes`, so `Mage.Sets` is served from its
classes directory, not a 62 MB jar.

A runner has no SSH key and never pushes, so CI sets
`FULLPOD_ENGINE_REMOTE=https://github.com/narfman0/mage.git` and the same
script clones the public fork over HTTPS (`browser-checks.yml`,
`engine-pin.yml`). The image's own clone is the HTTPS line in the
`Dockerfile`, which has no script at all.
