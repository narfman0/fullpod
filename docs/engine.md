# The engine — as built (2026-09-17)

XMage is the rules engine and the only authority on legality. It runs as
**one JVM per box**, `mage.player.seat.SeatHost`, built from our own XMage
fork (github.com/narfman0/mage, branch `fullpod`, checked out at
`engine/mage`, pinned by `engine/mage.pin` — `engine-fork.md`). The Python
server talks to it over a loopback socket in newline-delimited JSON. Every
seat — a person in a browser, an LLM pilot, XMage's own AI — is a player
object inside that JVM. Nothing else runs: no XMage server, no client
JVMs, no display. Why it is this shape and what it replaced: `rearch.md`.

## The seat host

`SeatHost` (Java, `Mage.Player.Seat` in the fork) scans the card DB at
start (pre-built in the image; ~4 s warm), prints `SEATHOST_PORT=<n>` and
serves. Requests carry an `id` their response echoes; requests on one
connection are handled concurrently, so one seat's blocking
`next_decision` never holds another. Commands:

| command | does |
|---|---|
| `create_game {game_id, format, seed, game_log_dir, seats[], offer_mana_sources, replay_from?, hold_through_seq?, snapshot?, snapshot_from?, cpu_window_secs?, snapshot_debounce_ms?, snapshot_interval_ms?, snapshot_stale_ms?}` | creates and starts a game; each seat is `{name, id?, kind: seat\|cpu, deck (.dck path), skill, max_think_secs?}`: `id` is the product's seat id ("You", "P2", "AI-1"), what every verb's `seat` names the seat by and what every reply's `seat` says, and `name` is the engine username, which XMage prints in its own log and tells players apart by and nothing else; a seat given no `id` is keyed by its `name` (the goldens' P1/P2). No two seats share an `id` or a `name` — a second is refused, not written over the first ([#24](https://github.com/narfman0/fullpod/issues/24)) — a CPU's `skill` is its search depth (at least 4) and, without `max_think_secs`, its think cap (3 s a point); `cpu_window_secs` (default 8, 0 = none) is the ceiling on CPU thinking per window ("The CPU's think" below). `snapshot: true` keeps `<game_log_dir>/snapshot.bin` current at top-level questions still open `snapshot_debounce_ms` (default 1,500) after they were asked, at most one completed write every `snapshot_interval_ms` (default 20,000), with a write held for an answer once one has been given up and the file is `snapshot_stale_ms` (default 60,000) old; `snapshot_from` loads that file instead of building a game and resumes it — every player in it needs a seat with its id (a board records each player's; one from before #24 recorded none and is matched by name), and a `seat` over a CPU player takes it over (`save-resume.md` "Snapshots"). The reply says `resumed`, `turn`, `swapped` |
| `snapshot {game_id, now?, final?}` | the saved board's status — `seq`, `turn`, `bytes`, `ms`, or the `error` that stopped it (also on every `next_decision` reply as `snapshot_error`); `now: true` writes one first if a question is open; `final: true` (a park) stops every write after it and waits out one in progress, so the status names the file that stays (#50) |
| `next_decision {game_id, seat, timeout_ms, busy_ms?, busy_known?}` | long-polls until the seat has a question, the game is over, or the timeout (`action_pending: false`, `timed_out`, plus the game thread's `engine_stack` so slow and stuck can be told apart). With `busy_ms` it also comes back early, `action_pending: false` with `busy`, when a CPU think or a snapshot write has run that long and its `key` isn't `busy_known`, and with `busy: null` when the known one ends. Every reply with a seat (this and `state`) carries the `perf` records since the last one ("Perf records" below). How a game stops is on every seat reply ("The end of a game" below) |
| `busy {game_id}` | what the table is waiting on right now when it isn't a person: `{seat, kind: cpu_think\|snapshot, since_ms, cap_s?, key}` or null |
| `choose_action {game_id, seat, …}` | answers it: `choice` (index, short id, `yes`/`no`), `pay` (a mana prompt's choice indices to pay with as one answer, a pool colour once per pip — "A payment as one answer" below), `attackers` (`all` or ids), `blockers` (`blocker:attacker,…`), `amount`, `amounts`, `pile`, `text`; `remember` beside the choice answers and stops the question being asked again ("Remembered answers" below); `held: true` says nobody was asked — the server answered on the person's behalf — so the CPUs' window keeps counting ("The CPU's think" below) |
| `state {game_id, seat}` | the board as that seat sees it, without a question |
| `rollback {game_id, seat, turns}` | undo (`game.rollbackTurns`) |
| `take_back {game_id, seat}` | XMage's UNDO for the seat: untap the mana it tapped at this priority window (`game.undo`; the window is rendered again over the restored state); a priority window carries `can_take_back` while the engine's bookmark stands (`pin/2026-09-18t`, `game-runtime.md` "Undo") |
| `concede`, `set {offer_mana_sources, auto_pay, full_control, forget_answers, max_think_secs, cpu_window_secs}`, `end_game`, `ping` | `concede` drops the seat's open question with it (the next poll never hands it out again) and every result for that seat says `conceded: true` (`pin/2026-10-01a`, [#32](https://github.com/narfman0/fullpod/issues/32)); `full_control` on: the seat is asked right after its own cast too (`game-runtime.md` "Your own cast is not a stop"); `forget_answers: true` drops the seat's remembered answers; `max_think_secs` names a CPU seat and sets its think cap, in whole seconds, from its next think on (a think already running keeps its cap; the product's CPU speed); `cpu_window_secs` (no seat) the game's window ceiling |
| `SeatHost --scan-only` | builds the card DB in `./db` and exits (image builds) |

**The end of a game** (`GameHost.finish`, `pin/2026-09-24a`): a game that
ended is `game_over: true` with `winner` — the winning seat's `name`, the
engine username the product seated it as — or `draw: true`; XMage's own
`getWinner()` is a sentence for its client ("Player X is the winner",
"Game is a draw") and is not sent. A game whose thread is gone while the
game never ended is `engine_died: true` with the thread's cause in
`error` ("game thread died: java.lang.OutOfMemoryError: Java heap
space") and **no** `game_over`: nothing was decided. `isOver()` (no more
questions will come) covers both; `threadDied()` tells them apart. Before
this pin a dead thread was `game_over` with `getWinner()`'s draw sentence,
which the board announced as "Winner: Game is a draw" (report
`fa5cec13dd`, an out-of-heap crash). The seat harness pins both shapes
(`GameHostTest` "aDeadGameThreadIsACrashNotADraw", and the concede test's
named winner). The winner is whoever has won, and an ended game without
one is a `draw` only once the game thread has finished with it (joined
for up to a second): a concede while nobody has priority (the starting
player's question, the mulligans) is processed on the conceding thread,
which ends the game before the game thread names its winner, and a
result read in that gap said draw (`pin/2026-10-01a`, #32;
`GameHostTest` "aConcedeBeforeTheStartingPlayerIsChosenIsALoss" and
"aConcedeAtTheMulliganWithNoChooserIsALossFromTheFirstPoll").

Inside, per game (`GameHost`): the game is created the way XMage's own
tests create one — `TwoPlayerDuel` / `CommanderFreeForAll`, players added
with their decks, a `Match` for the AI's simulations — no table, room,
chat or user. A `PlayerQueryEvent` listener does what `GameController`
does in the XMage server minus the network: each question the engine
asks a seat is recorded to the collectors, rendered, and parked on the
seat until an answer arrives; answers go back through the player's
`setResponse*` from a non-game thread. The game thread blocks inside
`HumanPlayer` while a question is open, exactly as it does for the
official client. The answer wakes that thread, which may ask and park
the *next* question before the answering thread returns, so the seat
forgets only the question that was answered, never "whatever is
pending" — the unconditional clear was a CI stall (engine waiting in
`chooseMulligan`, nothing pending) on loaded runners, 2026-09-17.

**`SeatPlayer extends HumanPlayer`** is the seat. Everything HumanPlayer
does — priority stops, holding priority, the combat loops, the response
window — is inherited; its `UserData` is the engine's default view with
`passPriorityCast` / `passPriorityActivation` turned on, XMage's own
client default (`pin/2026-09-18e`; `game-runtime.md` "Your own cast is
not a stop"), and Begin Combat and End Turn added to the phase stops on
both turns (`pin/2026-09-18u`: the engine passes an empty-stack window
at any step not in that set before the seat sees it, and the defaults
are the mains and the combat steps). Under full control
(`setFullControl`, `pin/2026-09-19a`) every step is a stop and the
pass-after-cast flags are off; `StopStepsTest` lists what reaches the
seat under each. One override: how mana is
paid. `playManaHandling`
hands what is still owed and the seat's untapped sources to **`AutoPay`**
(pin 2026-09-17m; the rule is an owner decision, 2026-09-17: the engine
must not make a mana choice for a person that changes what they have
left), which enumerates every way to pay and keeps the ways no other way
leaves at least as much up — plan A leaves at least as much as plan B
when B's untapped sources map one-to-one onto A's with each A source
making everything its B source makes, so a Forest leaves a dual up, a
dual leaves an any-colour rock up, and which of three Forests pays {G} is
one plan, not three. One plan left: it is paid without a word, one tap
per call (the pay loop calls back until the cost is met). More than one:
the payment is *ambiguous* — Forest or Island for a generic pip, a rock
or a land for {1}, two Forests or Ring-plus-Forest for {1}{G} — and a
person's seat gets the engine's own mana prompt, while a pilot's takes
the plan that wastes least, taps the fewest unclean sources, and keeps
the most kinds of mana up. Which seat is which is the
`offer_mana_sources` switch (`GameHost.setOfferManaSources`): the
product's one signal that a person sits here.

Only *tap-only* abilities are planned with for a person — a sacrifice,
life, counter or mana cost (Crystal Vein's second ability, Mana
Confluence, a Signet) is nobody's to pay but the player — and never
conditional mana (a Powerstone's; the condition isn't modelled). A
pilot's seat also plans an ability whose only costs are {T} and mana (a
Signet's `{1}`, a filter land's hybrid pip;
[#31](https://github.com/narfman0/fullpod/issues/31), `pin/2026-10-01a`):
the cost is more of the same payment, owed by another source tapped for
it — never the Signet's own mana, which arrives after its cost is paid,
and never another costly ability, so one level deep. A plan that taps a
Signet taps it first, with the taps for its cost carried along: the
engine asks for that cost inside the activation, and the seat answers
it from the plan rather than planning afresh. If the activation fails
anyway the payment goes on without costly abilities. A Signet left up
counts toward a plan's leftovers only while the free sources left up
could pay for it, and never stands in for a land, so a pilot paying
{2} from a Signet, a Plains and a Swamp taps a land into the Signet and
keeps the other land up. Before this a precon with Signets and two
basics could not cast its four-drop: the pilot's driver cancels every
mana prompt (Kaalia of the Vast, seen re-recording `precon-pod`). A source is *clean* when
nothing but the mana happens: no effect beyond it (Ancient Tomb's damage),
no becomes-tapped trigger (City of Brass), not a creature, no attachment.
A person's seat plans over clean sources only; an unclean one is theirs
to tap at priority or in the prompt, and its being on the board does not
make a payment ambiguous — or Ancient Tomb would turn every cast into a
prompt. A pilot plans over every tap-only source (it has no one to ask)
and prefers the clean. A spell that cares which colours paid for it, or
a cast past its convoke / delve step, still asks; so do the rare pips the
planner doesn't model (snow, {2/W}). Floating mana is spent before any
source is touched, so "tap your own lands, then cast" always wins. When
nothing at all can pay, the cast is cancelled with a message. A spell
with an alternate payment on offer — convoke, delve, improvise, assist
are the engine's *special actions*, one registered per payment round —
is a person's to pay by hand (the silent path steps aside and nothing is
cancelled while one exists); the prompt carries a `special` choice per
action (`pin/2026-09-18g`), and, while Convoke or Improvise is on offer,
a `note` saying which sources can still pay once it is used (any order
pays since `pin/2026-12-11b`; `board-ui.md` "Convoke and delve").
`AutoPayTest` is the planner on hand-built boards; `AutoPayGameTest` is
the rule on the cards themselves, through the engine with cheated boards
(a pilot's Kaalia off a Boros Signet and three lands; a person's seat
asked on the same board).

**A payment as one answer** (`pin/2026-10-15`, fullpod
[#84](https://github.com/narfman0/fullpod/issues/84)). Every mana prompt
a person's seat fires carries `suggested`: the indices of the choices to
pay with, a pool colour's once per pip — `SeatPlayer.suggest`, worked out
just before the prompt where the unpaid cost is: the floating mana the
cost can spend first (a pip of one kind from its own kind, then hybrid
and generic pips from colorless if any floats, else the most plentiful
colour), then `AutoPay`'s pilot choice over the clean sources for the
rest, Signets and filter lands included (a person confirms a suggestion,
so a costly tap is theirs to see and keep — the *silent* path still
never plans one for a person). Absent when the pips aren't modelled or
the clean sources can't cover what the float leaves. The answer
`choose_action {pay: [3, 5, 9, 9]}` is turned by `GameHost.payPlan` into
a string response, `plan:p3.0,p5.0,R,R` — a source's short id and the
index of the ability among that source's choices, or a colour's letter —
which is what the record keeps and the replay feeder sends again.
`SeatPlayer.setResponseString` keeps the string aside; HumanPlayer takes
an unknown string as "nothing paid, ask again", and when the pay loop
comes back round `playManaHandling` parses it on the game thread
(`parsePlan`): the pool pips first, then the sources, tapped for the
kinds the planner wants from exactly those sources — so a dual tapped for
{G}{U}'s {U} asks no colour (`currentlyUnpaidMana` is set to that one
colour, as the silent path's `tap` does), and a Signet's {1} comes from
the chosen land through `costTaps` — or, when the planner can't cover the
cost from them (a source it doesn't model, too few picked), in the order
given with the engine's own colour handling. One step per
`playManaHandling` call: a pool step unlocks its type for the loop's next
`assignPayment`, which spends one pip and locks again (the pool button's
own path); a tap step is skipped — and the rest of the plan dropped, the
prompt the person's again for what is left — when the engine no longer
allows it. A plan that covers only part of the cost comes back for the
rest the same way. Pilots take the suggestion as their answer whenever a
prompt reaches them with one (`pilot.routine`). `AutoPayTest`
"picksListEveryTapOfTheChosenPlan" is the plan as a list; `AutoPayGameTest`
"aSuggestedPaymentIsOneAnswer", "aPlanTapsEverySourceWithoutAFurtherPrompt",
"aDualInThePlanAsksNoColour", "floatingManaIsSuggestedFirstAndSpentInThePlan",
"aPlanThatUnderpaysComesBackForTheRest" and
"aSuggestionMayIncludeASignetAndPaysItsCostFromTheChosenLand" are the
answer through the engine.

**What the mana prompt offers** (`pin/2026-09-23a`, report `8c560a8728`)
is the seat's own sources, `SeatPlayer.manaSources`: every object whose
mana abilities XMage would let this player use right now
(`getUseableManaAbilities`, the check its client makes when a person
clicks a card during a payment), permanents first, then cards in hand
(a Simian Spirit Guide), each ability by its rule text. The prompt used
to walk the view's playable list, and XMage leaves that list empty while
attackers are declared (`PlayerImpl.SILENT_PHASES_STEPS`). That is where
an attack tax is paid (Propaganda, Ghostly Prison, Sphere of Safety,
Windborn Muse, Norn's Annex…), so a person's "Pay {2} to attack?"
reached a prompt offering only Cancel, and the attack was dropped.
Every other payment already listed its sources. The "nothing can pay,
cancel" check above uses the same list, so a source in hand counts.
`AttackTaxTest` is Propaganda through the engine, with three lands and
with a card in hand.

**What a source really makes** (`pin/2026-09-23d`, report `3b9a9dfa92`).
A printed mana ability is not what a board produces: Mana Reflection,
Nyxbloom Ancient, Caged Sun and Mirari's Wake replace the
`TAPPED_FOR_MANA` event, so a Forest that reads "{T}: Add {G}" adds
`{G}{G}`. `getNetMana` answers the printed value, and both readers of it
were wrong for it — `AutoPay` planned four taps for a cost the board pays
in two and asked a person a question the rules had already settled, and
the prompt's sources reached the browser as rules text, where a selection
making six mana counted three of four and **Pay** stayed dark until lands
that needn't be tapped were. `ManaMade` runs the replacement the engine
runs when it works out what a player could pay
(`ManaOptions.checkManaReplacementAndTriggeredMana`), over one
`createSimulationForPlayableCalc` copy per question — replacing an event
is not a read-only act. `SeatPlayer.sources` plans over what the tap
really adds, and every prompt choice carries it as `produces`
(`"{G}{G}"`; several ways of one size are that many `{Any}`, ways of
different sizes carry nothing and the client falls back to the text).
The replacements, not the triggers: mana that arrives through a
triggered mana ability (Zendikar Resurgent) still counts as what it
reads, which can leave the seat asking — never claiming mana that isn't
there. `AutoPayGameTest` plays Reflection both ways: the one Forest that
pays `{1}{G}`, and the prompt that says `{G}{G}`.

**Attacking with everything against an attack tax** (`pin/2026-09-23b`).
XMage's "All attack" (`HumanPlayer.selectAttackers`, the `special`
answer) skips every creature a pay-cost effect applies to, so the tax's
own "Pay {X} to attack?" never runs; upstream's desktop client then
shows the attackers window again, and the seat's batch used to OK it,
so "Attack with everything" against Propaganda attacked with nothing.
Now `GameHost.batchAttack` checks first
(`checkIfThereArePayCostToAttackBlockEffects`, against the named
defender, or every defender for a bare `all`): with a tax in play,
`all` becomes the per-attacker batch — each possible attacker in turn,
at the `all>P2` defender unless it is forced elsewhere, then the
confirm — and each goes through `declareAttacker` and is asked. With
no tax, `all` stays the one `special` call. While the batch waits on an
attacker or the confirm, the tax's yes/no and everything its payment
asks (the mana prompt) go to the person without ending the batch
(before, even an attack by id logged "Combat declaration interrupted:
Pay {2} to attack?" and needed an extra Done); paid, the creature
attacks, declined or unpayable, `declareAttacker`'s undo drops it and
the next one goes. As a backstop the confirm never OKs a window that
still offers a creature of the batch the person wasn't asked about: the
window comes back with a line naming it and the cost's source ("Grizzly
Bears has an attack cost (Propaganda): tap it to pay, or confirm without
it"). A bare `all` at a pod with a tax on some defender gets the
engine's defender question per creature; the board always names one
(`all>P2`). `AttackTaxTest` answers `all` too: one Bears paid, two
with one declined, two with mana for one.

**`DecisionRenderer`** turns each of the engine's 15 query kinds into the
decision JSON the server reads (`bridge_protocol.py` translates it for the
client; the shape is documented there): `action_type` (`GAME_ASK`,
`GAME_SELECT`, `GAME_TARGET`, `GAME_PLAY_MANA`, `GAME_CHOOSE_ABILITY`,
`GAME_CHOOSE_CHOICE`, `GAME_CHOOSE_PILE`, `GAME_GET_AMOUNT`,
`GAME_GET_MULTI_AMOUNT`), `response_type`, `message`, `choices` with
`index` / `id` (short id) / `name` / `action` (`cast`, `land`, `activate`,
`mana`) / cost, the `special` choice for the engine's "Special" answer, `combat_phase`, `already_attacking`,
`incoming_attackers` (with `min_blockers` for menace), a `blocker`
choice's `can_block` / `block_reason`, `yes_text` / `no_text` (the engine's button labels; on venture's fork `yes_detail` / `no_detail`, each room's text),
`required`, a several-targets round's `chosen` / `done_text`, piles, amount bounds, `context` (`T7 Precombat Main/Precombat
Main (You) YOUR_MAIN`), and the board (`Views`: every seat's life, hand
for the seat itself, battlefield, graveyard, exile, mana pool, counters,
command zone, monarch / initiative / designations, land drops against
the allowance, `out`, in turn order from the seat itself with
`turn_order` — the engine's cycle, which runs opposite to seating order,
`pin/2026-09-18p`), stack and combat. Every stack item says what put it
there — `kind`: `spell` (a spell, or a copy of one), `activated`, or
`triggered` for a trigger the game added on its own (`Views.stackKind`
off the `StackAbilityView`'s `AbilityType`, `pin/2026-09-28b`,
`StackKindTest`) — which is how a hold through the stack tells a seat
responding from the stack resolving (`board-ui.md` "Hold Pass"). Short
ids come from the game's own
`ShortIdRegistry`, so a card keeps its id from hand to stack to
battlefield. The commander in the command zone is offered as a `cast`
with `from: "command"`; a double-faced card's face is not a second choice;
a hand card whose only play is a granted ability (Satoru's ninjutsu on a
Blightsteel Colossus) is an `activate` with the ability's text, not a
twelve-mana cast; a card castable from the graveyard or exile is a `cast`
(or `land`) `from` there, the way it is cast ("Flashback {2}{U}") as
`ability` in the cost's place and the card flagged `playable` in its zone
(`pin/2026-09-18s`, `ZonePlayTest`); an {X} announcement's `max` is the most mana the seat
could make (`mana_available`), not the engine's unbounded value.

Text is flattened for prompts (`Fmt.stripHtml`: tags dropped, `<br>` to
": ", the `[58c]` object refs removed) but not for `rules` lists
(`Fmt.rules`, 2026-09-18): the engine writes rules as markup for its own
client, and that markup is the printed card's — `<i>Channel</i> &mdash;`
is an ability word, a trailing `<i>(…)</i>` is reminder text, `<br>` and
`&bull;` are a modal spell's lines. Stripping it lost the italics and
left `&mdash;` half-decoded; passing it through keeps the information
once. The web client renders exactly that vocabulary (`RulesText`: `<i>`,
`<b>`, `<br>`, the entities the engine uses) and shows anything else as
literal text; the pilots' prompts carry it verbatim. One-line labels
built from rules (`text`, `ability_text`) stay flattened. The engine's
dynamic hints — appended to a card's rules after a `<hintstart/>` marker
in a started game — are split off as `hints: [{text, kind}]`
(`Fmt.splitRules`, `pin/2026-09-18h`; `board-ui.md` "Hints"), and a
permanent's `modified` compares the rules alone.

Batch combat answers (`attackers=p1,p2`, `blockers=p5:p1`) are played out
against the engine's own re-asks — one id per loop, the attacker on the
engine's target question, then the confirm — and abandoned with a message
if a trigger interrupts. A block pair is checked before it is sent
(`Blocks`): an illegal one is dropped with a chat line and the window
comes back unconfirmed, and the engine's "Select attacker to block"
never reaches the seat (`board-ui.md` "Blocking: only the blocks the
rules allow").
**At a pod each attacker names its defender** (`pin/2026-09-18q`/`r`,
2026-09-18): with two or more opponents `HumanPlayer.selectDefender` asks
"Select a player, planeswalker, or battle to attack" after every
attacker (once for "All attack"), which used to clear the batch as an
interruption and reach the person as a stray target prompt — 2N+1
prompts for N attackers. The attackers window carries `defenders`
(`{id, name, kind: player|planeswalker|battle, controller?}`, players
first, by name), an attacker restricted to some of them (goaded, "can't
attack you") carries its own `defenders` subset, and the empty re-ask
once everything is attacking is flagged `confirm`. `attackers=p1>P2,p3>P3`
or `all>P2` names one per attacker (a defender's short id or name): a
DEFENDER step in the batch answers the engine's question, is skipped
when the engine never asks (one legal defender), and a defender question
with no step behind it — a bare `p1` — is the person's; the batch waits,
since the engine returns to the attackers window after it. Sources of a
prompt (`source.id`) resolve by the name beside the log ref: three hex
digits are 4096 buckets and a pod is ~400 objects, so a ref alone named
the wrong card. `PodAttackTest` plays a four-seat game through both
shapes; the `pod-attacks` golden replays them on every build.

## Why an unlit card is unlit (2026-09-19)

The engine leaves an object out of `canPlayObjects` and never says why:
`ActivatedAbilityImpl.canActivate` answers with an `ActivationStatus`
(yes/no plus the permitting object), so XMage's own client can't say
either (`engine-ui-surface.md`). The owner's case, game `614abc8c5690`
T10: Survival of the Fittest, `{G}` up, no creature card in hand —
right, and unexplainable.

`Unlit` derives the reason from the same checks `canActivate` and
`getPlayable` make, in the order the engine makes them, and hangs it on
the card as **`not_playable: {reason, ability?}`** — on a hand card, on a
battlefield permanent with at least one non-mana activated ability, and
on a commander still in the command zone (the card a Commander player
asks about most, and the one whose answer the tax is about: the ladder's
`costModification` folds `CommanderCostModification` into the cost the
reason names, so a second cast reads `needs {2}{W}{U}{B}`) — whenever
`canPlayObjects` leaves it out. One reason per object, the first check
that fails:

| check | reason |
|---|---|
| a land outside a main phase of your own turn (`isActivePlayer`/`canPlaySorcery`) | `sorcery speed` |
| a land whose drop is spent (`landsPlayed >= landsPerTurn`) | `land already played this turn` |
| sorcery speed and this is not a moment for it (`SpellAbility.spellCanBeActivatedNow`; `TimingRule.SORCERY` plus the `ACTIVATE_AS_INSTANT` asThough for an ability) | `sorcery speed` |
| a `{T}` cost the source can't pay (`TapSourceCost.canPay`) | `tapped` / `summoning sick` |
| a non-mana cost that can't be paid (`Costs.canPay`, per cost) — the Survival answer | `can't pay: discard a creature card` (the cost's own text, the engine's wording) |
| the mana (`getManaAvailable` against `canPayMinimumManaCost`, cost reduction and `adjustX` applied — the seat exposes the engine's own affordability check as `SeatPlayer.canAffordMana`) | `needs {1}{G}, you can make {G}` |
| everything above passes: a condition, a per-turn limit, a target it has none for, an effect that forbids it | `no activations left this turn`, else `an effect or a condition stops it` |

The land rows come first, and in that order, because playing a land is a
special action: `PlayLandAbility` leaves `ActivatedAbilityImpl`'s default
`INSTANT` timing and makes the turn check inside its own `canActivate`,
so the generic sorcery-speed row never fires for one — and the drop only
resets on your own untap (`Turn.beginTurn`), so a spent drop is still
spent on every opponent's turn and the moment has to be asked first. The
same order carries a modal double-faced card's land half, whose wrong
answer would otherwise outrank the front face's right one under the
*furthest* rule below.

An object with several ways to be played — a permanent with two
abilities, a split card's halves — is asked about each and reports the
one that got *furthest*, with `ability` naming it: what is closest to
playable is what a person can act on. It is a reading and never a
control: the window offers none of these, and a `RuntimeException`
anywhere in the ladder is logged and dropped rather than failing a
render.

Cost: the ladder runs on `createSimulationForPlayableCalc()` (a playable
calculation must not touch the running game), for this seat's own unlit
objects only, once per `render`, and only at a `SELECT` priority window —
never a combat declaration, never the `state` poll. On the `precon-pod`
golden (four 99-card seats, 401 decisions of which 340 are priority
windows) the seat replay goes from 3.8–4.0 s to 4.4–4.5 s: about **1.5 ms
per priority window**. `UnlitReasonTest` is the ladder on the cards
themselves through the engine — Survival with and without a creature in
hand, a tapped `{T}` source, a creature cast this turn, a sorcery and a
land at Begin Combat, Marwyn waiting in the command zone, and two mana
lines. The goldens treat `not_playable` like `rules` and `hints`: derived
engine wording, not compared.

What the seat does **not** derive: which condition an ability wants
(`AbilityImpl`'s `condition` has no accessor, so a failed condition is
the generic line) and the alternative costs `canPlay` also tries (a
flashback cost is not what "needs …" names). The engine's own rules hints
(`hints`) render beside the reason, not folded into it.

## Remembered answers (2026-09-19, `pin/2026-09-19e`)

XMage keeps three per-player memories for a game, all of them the
engine's own; the seat hands them the keys and stores nothing
(`board-ui.md` "Always answer this the same way").

- **A yes/no ask** carries `original_id` (the asking ability — absent
  when nothing asked, a mulligan) and `auto_answer_text` (the question
  with the source's name as `{this}`). `choose_action {choice: "yes",
  remember: "ability" | "text"}` answers and sends
  `REQUEST_AUTO_ANSWER_ID_YES` / `…_TEXT_NO` and friends with the key the
  engine looks answers up under, so `HumanPlayer.chooseUse` answers the
  repeats without asking.
- **A trigger-order pick** takes `remember: "first" | "last"`
  (`TRIGGER_AUTO_ORDER_ABILITY_FIRST`/`LAST` with the chosen ability):
  that ability goes first or last every time it triggers with others.
  Each copy of a card is its own ability, so each is remembered once.
- **A trigger run** takes `remember: "rest"` (2026-09-28, `pin/2026-09-28c`):
  the chosen trigger goes first now and the seat puts the rest of the
  run on the stack itself, in the engine's order (a remembered first/last
  still honoured), asking nothing more — "Auto-order" as one round trip.
  Not a memory: the run is the triggers the answered prompt was about
  (`SeatPlayer.chooseTriggeredAbility`, `TRIGGER_AUTO_ORDER_REST`, the one
  fork action in `PlayerAction`), and the first batch with a trigger the
  seat was not asked about is asked as usual. XMage on its own orders
  identical triggers without asking only when *every* one still waiting
  reads the same (`HumanPlayer`'s `autoOrderUse`, all-or-nothing on the
  list): one different text and each is a question, the identical ones
  too — report `b1e2a45dc3`'s fifty-three landfall triggers of three
  texts were fifty-three prompts.
- **The replacement-effect order** is a list question with the engine's
  own "Remember answer" special, published as `remember_text`;
  `remember: "answer"` sends the `#`-prefixed key
  `HumanPlayer.chooseReplacementEffect` keeps.

The memory is registered *before* the answer goes back: the game thread
is parked on the question until then, so a trigger memory still finds
the triggers the question was about. `set {forget_answers: true}` is the
three reset actions. An invalid `remember` for the question is a
`invalid_choice` the answer is refused with.

**In the record.** A remembered answer means fewer questions, so a
resume replaying the record would be asked one the record has no answer
for — the feeder saw an ASK where a SELECT was recorded and refused the
resume. The decision that carried it therefore records
`response.remember` — the scope alone, since an ability's id is new
every game — and `ReplayFeederCollector` applies it from the live
question before feeding the recorded answer, and into its own record, so
a resumed game can be resumed again. The `wardens-remembered` golden is
that game (both replay modes), its trigger runs auto-ordered too
(`--remember` on the recorder).

## What a seat looked at (2026-11-25, `pin/2026-11-25`, [#93](https://github.com/narfman0/fullpod/issues/93))

Every result built for a seat (`next_decision`, `state`) carries
**`looked_at`** while the seat has looked at cards since its last answer
of its own: a list of piles, oldest first, each `{name, cards}` — `name`
the engine's window title with its markup and object ref stripped
("Kinnan, Bonder Prodigy [1]": the source and its zone-change counter),
`cards` each a `cardInfo` with its short `id`.

The seat keeps the piles itself. XMage's own copy (`GameState.lookedAt`)
does not outlive the look: `PlayerImpl.lookAtCards` adds the pile and
calls `fireUpdatePlayersEvent`, which sends its client a fresh view and
clears every looked-at pile in the same call. Its Swing client has the
window open by then; a seat is only handed a view when it is asked
something, so a look with no question behind it — Kinnan's "look at the
top five" with no non-Human creature among them, every "look at the top
card" — never reached a result at all (report `82579e0390`: {7} spent,
five nameless "puts a card on the bottom" lines). `SeatPlayer` overrides
`lookAtCards` (the one-card overload and the `Cards` one the other two
end in) and keeps `Look {name, ids, cards}` with the `CardView`s made at
that moment, so a pile reads the same after its cards have moved to the
bottom of the library or onto the battlefield. `Views.lookedAt` renders
the kept looks, then any pile the engine's state still holds that the
seat did not keep; one both hold is listed once.

- **Until the seat's own answer.** `choose_action` forgets the seat's
  looks as it sends the answer (`GameHost.answering`, before the game
  thread wakes and can look again) — unless the answer is `held: true`,
  the server passing a window for the person ("The CPU's think"): nobody
  was shown that result, so the pile rides on through every held pass. A
  refused answer (an `invalid_choice`) forgets nothing.
- **A look that comes with a question** shows on that question and is
  gone with its answer: Kinnan with two creatures to take asks "Put a
  non-Human creature card onto the battlefield?" over the five, and the
  pick after the Yes offers the two without the pile.
- **The same look twice is one pile.** A second look under the same title
  with the same cards replaces the first; the one-card overload adds its
  card to the last pile of that title, as the engine's `LookedAt.add`
  does. Different cards under one title (Kinnan activated twice before an
  answer) are two piles.
- **Only the looking seat.** The looks are a field of that seat's player
  and `situation` renders only its own.
- **Not part of the game.** The field is transient and never copied: a
  simulation's or a bookmark's copy of the player starts with none (and
  a look inside a simulated game or a playability check is not kept in
  the first place), a snapshot does not carry it, and a restore leaves
  the live seat's as they are. `rollback` forgets every seat's looks —
  the turns they were made in are undone — and a replayed question
  (`replay_from`) forgets the seat's, as the answer it stands for did.
  Known limit: a pile on screen when a game is parked is not there after
  the resume.

`LookedAtTest`: Kinnan activated over five cards with nothing to take —
the first result after it is the priority window with the five, `state`
agrees, the other seat's results and state never carry it, it is still
there after a held pass and gone after the seat's own; a copy and a
serialized seat carry none; the ask-then-pick shape is one pile; a
rollback forgets it.

## A refused target says why (2026-11-25, `pin/2026-11-25`, [#94](https://github.com/narfman0/fullpod/issues/94))

A target question that directly follows this seat's pick of a target the
engine refused carries **`note`**: the engine's own line for the refusal,
the source's name first and its object ref dropped — `Ground Seal: Cards
in graveyards can't be the targets of spells or abilities.`

XMage offers a target question's candidates by the target's filter and
judges a pick when it is made: `TargetImpl.addTarget` raises a `TARGET`
event, a rule-modifying effect (`ContinuousRuleModifyingEffect`: Ground
Seal's `CantBeTargetedAllEffect`) refuses it,
`ContinuousEffects.preventedByRuleModification` writes its line — to the
game log by default, to the player alone for an effect built that way —
and `HumanPlayer.chooseTarget` goes round its loop and asks again. The
seat saw the same prompt with no word (report `76ced52941`: Lidless Gaze
under Ground Seal picked three times for Treason of Isengard). A
permanent or a player such an effect protects is never offered — their
`canBeTargetedBy` asks the same check silently — so in practice this is
cards in a graveyard, and anything else whose target type does not ask.

`GameHost` notes the pick as it sends it (the id, the question's message,
where the game log stood), and when the next question for that seat is
rendered attaches the line as `note` only if all of this holds: it is a
target question with the same message, it still offers the pick, the pick
is not among its `chosenTargets`, the engine's own check of that pick
against the rule-modifying effects says refused
(`SeatPlayer.targetRefused`: the same `TARGET` event, silent mode, for
the ability the seat's `chooseTarget` is asking for), and a line of the
engine's shape (`<source> [ref]: <text>`) was logged, or told to the
seat, since the pick. The pick is forgotten at that next question
whatever it is, so nothing later carries the note; a pick made by a
replay or by a combat batch is never noted. The candidates are as the
engine lists them: the refused card is still offered.

The mana prompt's `note` ("Once Convoke is used, …", above) is the only
other use of the field and is unchanged; `bridge_protocol.decision_meta`
passes either through.

`TargetRefusedTest`: an opponent's Ground Seal, Opt in the graveyard,
Treason of Isengard cast — the first ask has no note, the re-ask after
picking Opt has the line above (and again after picking it again), and
the question after declining has none.

## The record

Every game writes `server_game_events.jsonl` in its game dir through the
engine's collectors (`ServerGameEventLogCollector`: `game_start`,
`turn_change`, `phase_change`, `game_action`, every `decision` with its
`response`, `game_end` — no board snapshots; a game to turn 3 is ~10 KB).
Deck cards get their short ids at `create_game` in seat-then-decklist
order, so a card is the same `p12` in a game and in its replay. A seeded
game draws from a generator of its own, bound to its game thread
(`RandomUtil.bindThread`, `save-resume.md` phase 7), so games running at
once replay independently. The server tails it into the event stream, and
it is what a resume replays: `create_game` with `replay_from` and
`hold_through_seq` makes the engine's `ReplayFeederCollector` answer the
recorded decisions first while no seat sees a question at or below the
hold; `replay_status.json` reports progress and any divergence
(`save-resume.md`). A decision still open when a game ends — the app
ended or parked it, or a report was filed at that very question — is
written last with an `open` response (pin 2026-09-17i), so the record
shows what was being asked; a replay skips it and the live game asks it
again, and the server's resume hold stops at the last answered one.

## The CPU's think (2026-09-22, `pin/2026-09-22b`, report `bea1272d66`)

A `cpu` seat is **`SeatCpu extends ComputerPlayer7`**, in the seat module
(no upstream file changes). ComputerPlayer7 thinks at its main phases and
combat steps: one simulation (`addActionsTimed`) on the shared pool,
bounded by `maxThinkTimeSecs`, which the engine reads at the start of
every think and waits on in whole seconds. SeatCpu adds:

- **The seat's cap**: `max_think_secs` at `create_game`, `set` mid-game
  (from that CPU's next think), re-applied on a snapshot resume so the
  spec wins over the file. Upstream's rule without it: 3 s a skill point.
  Its copy constructor carries the cap and node limit, which
  ComputerPlayer6's drops (a copy had a 0 s cap). The product's CPU speed
  (`ai-opponents.md` "CPU speed") is this cap: `create_game` sends the
  table's, and the host's change mid-game is one `set {seat,
  max_think_secs}` per CPU seat. `setMaxDepth` exists, but nothing on the
  socket reaches it: the speed setting changes the cap only.
- **The window ceiling**: a window is the stretch between two answers a
  person gave (it ends when a seat's question is *answered*, or the turn
  changes). Once the CPUs have spent `cpu_window_secs` thinking in it, each
  think is capped at what is left, at least 1 s, so a 4-player window of
  three CPUs at a 3 s cap and an 8 s ceiling is at most 3 + 3 + 2 s of
  thinking. A **held** answer — `choose_action {…, held: true}`, the
  server answering on the person's behalf with nobody asked: a "Pass until…"
  hold's pass, a routine window it skips (`seat_loop.py`,
  `bridge_protocol.HELD_PASS`), and since 2026-11-27 every answer a
  "Repeat ×N" gives again, which are casts, targets and payments rather than
  passes (#97, `game-runtime.md` "Repeat ×N") — does not end the window, so
  the person's wait through a run of them is what the ceiling bounds. Until
  `pin/2026-09-28a` the window reset when a seat was *asked*, and a held
  pass is an ask and an answer, so a hold through 29 Scute Swarm landfall
  triggers gave two CPUs a fresh 3 s each per trigger: three minutes
  (report `a374dd040c`).
- **The memo** (`pin/2026-09-28a`, the reporter's "query AI for duplicate
  triggers only once"): a run of identical triggers is the same question
  each time, and ComputerPlayer7 simulates each from scratch until the
  clock stops it. So when the CPU passes at a priority whose stack top is
  an *opponent's* triggered ability, it remembers the question — turn,
  step, active player, the trigger's controller, rule text and targets,
  and its own position: hand size, permanents, untapped ones, life,
  playable count — and the next priority with the same key is passed
  without a simulation, recorded as a `cpu_think` with `ms: 0, memo:
  true`. Anything of its own changing, a spell or a different trigger on
  top, or its own trigger, misses the memo and thinks as before; a think
  that acted clears it. Keyed conservatively on purpose: an identical
  drain trigger changes its life and thinks again. (ComputerPlayer6
  already skips a simulation when the state is the one its last tree
  foresaw — its "chain" — which is why a run's second trigger often has no
  `cpu_think` record at all; a pass from the chain memos too.)
- **Timing** every think and window into the perf records below.
- **The loop guard** (`pin/2026-09-30a`, report `078b7f4b49`): an act
  that repeats the same abilities with the same targets at the same board
  for the fourth time in one turn and step is a pass instead, recorded as
  `cpu_loop_break`. The search itself no longer offers an action that
  leaves the board as it found it (`engine-fork.md` "XMage's CPU: an
  action that changes nothing"), which is what Seeker of Skybreak
  untapping itself was; the guard is for the cycles the search can't see.

Measured in the harness (`CpuPerfTest`, eight Scute Swarms, the CPU with
seven instants in hand so a think has a tree to search, a 2 s cap, a 3 s
ceiling): the held-window fix alone leaves a run of eight triggers at four
simulations of 550, 270, 280 and 240 ms (every other trigger from the
chain), the fourth already at the ceiling's 1 s floor — on the reporter's
board, where every think ran to its cap, that is still a full 1 s think
per trigger per CPU, two minutes for the second land's sixty triggers. With
the memo the run is one simulation and seven 0 ms passes.

What it can't change: the simulation pool (5 threads) and the node counter
are static in the JVM, shared by every game, and the engine's `task.get`
starts its clock when the think is *submitted*, so a think queued behind
other games' spends its cap in the queue. The node limit (5,000) is never
reached on a big board: each node is a full game copy and the clock runs
out first.

Known limits: an LLM pilot's routine passes (`pilot.py` `routine`) are not
`held` — a pilot's seat ends the window at every answer, as a person's
does — and a person's pass at a question they saw is never held, so a run
of triggers passed by hand still gives each trigger a fresh window (the
memo still spares the CPUs their thinks there); the memo only covers a trigger on top of the stack, so a spell cast over the
run thinks, and the trigger under it thinks once more after it resolves.

The product sends skill 1 (depth 4), the table's CPU speed as the cap
(2, 4 or 8 s; Quick's 2 s by default) and an 8 s ceiling (`xmage_game.py`
`CPU_SKILL`, `CPU_WINDOW_SECS`, `seats.CPU_SPEEDS`; recorded on
`game.created` as `cpu`, a change as `rules.changed`); `ai-opponents.md`
"Think time" has why and the numbers, "CPU speed" the setting.

**What a think holds** (2026-09-24, `pin/2026-09-24b`). A think is
depth-first: each action it tries is one game copy, the best line is kept
and the rest dropped, so it holds a few copies at a time — except at a
*triggered ability with targets*, where `SimulatedPlayer2.triggerAbility`
copies the game once per target option and hangs them all on the tree at
once. A four-player commander game copy is megabytes (every card in every
zone, libraries included), and target options on a big board are
thousands: Inferno Titan's "3 damage divided among one, two or three
targets" over thirty distinct creatures was ~5,500 options, because
`TargetOptimization` kept one target from *every* group of alike
permanents even when the groups outnumbered its limit. That is what ran
the box's 1.5 GB heap out on turn 28 (report `fa5cec13dd`): three CPUs
each simulating the Titan's trigger and timing out at its cap (the log's
"unknown use case (too many possible targets?)" three times over) inside
a loop that never looked at the interrupt — so, as far as the log can
say, each cancelled think went on copying while the next one started. Two upstream-shaped fixes in the AI
classes (`engine-fork.md` "XMage's CPU: a trigger's target options"):
the grouping stops at its limit (random groups, a target from each —
Inferno Titan: at most six targets, 56 options), and a trigger simulates
at most 30 options, evenly spread, and stops copying once its think is
interrupted. `Mage.Tests` `AI/basic/TriggerOptionsMemoryAITest` pins
both on a big board with 90-card libraries: before, casting Inferno Titan
or Deepglow Skate ran a 1 GB test heap out; after, each think takes well
under a second.

## Perf records (2026-09-22)

`GameHost` keeps a ring of the newest 256 records a game produced and
drains it onto the next `next_decision` or `state` reply as `perf`, the
way it drains `recent_chat`:

```json
{"kind": "cpu_think", "seat": "AI-2", "turn": 27, "step": "PRECOMBAT_MAIN", "ms": 3004, "cap_s": 3,
 "timed_out": true, "nodes": 212, "depth": 4, "permanents": 54, "stack": 1, "at": 1789942700123}
{"kind": "cpu_think", "seat": "AI-2", "turn": 27, "step": "PRECOMBAT_MAIN", "ms": 0, "cap_s": 3,
 "timed_out": false, "memo": true, "depth": 4, "permanents": 55, "stack": 28, "at": 1789942700140}
{"kind": "cpu_window", "seat": "AI-2", "ms": 3150, "thinks": 1}
{"kind": "table_window", "seat": "You", "ms": 9012, "thinks": 6, "held": 3}
{"kind": "snapshot", "seq": 735, "bytes": 4839120, "ms": 2140, "park_wait_ms": 12}
{"kind": "snapshot", "seq": 741, "ms": 380, "park_wait_ms": 3, "aborted": true}
{"kind": "snapshot", "seq": 802, "held": true, "bytes": 262144, "ms": 31, "park_wait_ms": 2}
{"kind": "answer_blocked", "seat": "You", "ms": 1600, "by": "snapshot"}
{"kind": "cpu_loop_break", "seat": "AI-2", "turn": 16, "step": "PRECOMBAT_MAIN", "action": "untap target creature.", "repeats": 3, "at": 1789942700200}
```

`timed_out` is a think that ran to its cap (the engine swallows its own
timeout); `nodes` is the static counter, exact when one think runs at a
time and an upper bound otherwise; `memo: true` is a pass from the memo
(no simulation, no `nodes`). A `cpu_window` is recorded only when it had a
think. A `table_window` is all the CPUs' thinking between two answers a
person gave, `held` how many held answers it ran through (absent when
none). `answer_blocked` is an answer that waited over 100 ms for the game
lock. A `snapshot` with `held` is a write an answer waited for rather
than aborted (the staleness bound, `save-resume.md` "Snapshots"). `seat` is the seat's id (#24; it was the engine username before), which the driver passes to the stream as it is (`engine.perf`, "The server
side" below).

The seat JVM also logs now: `seat_engine.py` writes a log4j config next
to it (root at ERROR, `mage.player.ai` at WARN, `mage.player.seat` at
INFO) into `seat-host.log`, so ComputerPlayer6's "AI player thinks too
long" warning (player, battlefield size, stack, freeze chain) and the
seat host's stall lines land on the box; before, log4j had no appender
and dropped them.

## The engine's files (2026-10-06, #81)

Everything the JVM reads from `$FULLPOD_HOME` is put there by the boot
that starts it, from the image (or, on a dev box, the checkout `make
engine` built), so a volume carries nothing the engine needs from one
boot to the next (`production.md` "No volume"):

- **The card DB** (`engine/seat/db`, the JVM's working directory) is the
  image's `Mage.Player.Seat/db` (built by `prewarm`, `SeatHost
  --scan-only`), copied on **every** boot over what is there
  (`seed_card_db`). It used to be copied only when missing, so a volume
  kept its first boot's DB through every pin move and the engine
  reconciled an old DB against new classes. The copy runs before the JVM
  starts — a watchdog restart reaches it only after the old JVM exited —
  into `db.new` beside the live one, which is then renamed away and
  replaced, so a boot that dies mid-copy leaves the old DB or none, never
  half of one, and the next boot copies again. A checkout with no built DB
  (`prewarm` never ran) has nothing to copy: the home's own DB stays, and
  the engine builds or updates it itself. Its cost is `engine.card_db`
  (`mb`, `seconds`; `deploy-fly.md` §13).
- **The classpath file** (`classpath/seat-<pin>.deps.txt`) is rewritten
  from the shipped `target/classpath.txt` every time it is asked for
  (`seat_classpath`), through a temp file, since a golden run and a server
  can ask at once. Maven resolves it only where nothing was shipped and
  nothing is cached — a checkout built some other way than `make engine`.
- **The log config** (`engine/seat/log4j.properties`) was already
  rewritten every boot.

The log itself (`engine/seat-host.log`) is still appended across boots and
is what `client.py engine-log` tails. Its WARN and above also reach the
app's stdout, so `fly logs` has them without a `fly ssh` session: a second
log4j appender writes them to the JVM's stdout, one line each behind
`FULLPOD_LOG ` and with no stack trace (`%throwable{0}`, which also keeps
log4j from printing the trace after the line — it is in the file, through
stderr). The app already reads that stdout for the port line; a prefixed
line becomes an `engine.log` record (`engine_level`, `line`) instead of a
line in the file, which has it already. It is logged at INFO: the health
page's WARN+ count is the app's own, and a CPU that thinks too long is not
a server error. At most 30 lines a minute are forwarded; the rest are one
`engine.log_suppressed` (`lines`) when the next minute starts or the
engine stops. A multi-line message is prefixed on its first line only, so
its later lines land in the file twice; the JVM's own stderr (an
`OutOfMemoryError`, an uncaught exception's trace) is not log4j and
reaches stdout never — which is what the bucket copy is for.

**Each boot's part of the log goes to the bucket** (`blobs.py`, the same
one as the games, or its directory stand-in) as
`engine/logs/<boot-ts>.log.zst` — the boot's UTC start, `20261006T120000Z`
— zstd-compressed, holding the lines from where that boot began appending
to where the file ended when it was taken (`SeatEngine.log_segment`,
`upload_log`). Twice:

- **On an engine crash.** The watchdog takes the dead boot's segment the
  moment it sees the exit, then starts the upload as a task beside the
  park (`ops._upload_crash_log`), not before it: the park and the restart
  never wait on it, and the restart's new boot starts a new key. This is
  the copy with the `OutOfMemoryError` in it.
- **At park**, when the process goes away (a promotion, a restart): after
  `shutdown_all` and the JVM's stop, so the park's own lines are in it,
  and outside the park's 20 s bound.

Each upload runs off the event loop and is bounded (10 s, then the caller
goes on without it). A failed one is `engine.log_upload_failed` (`why`,
`error`) and is dropped, not retried: the lines are still in the local
file, and the next upload of the same boot (the park after a crash's
boot) writes the longer segment over the key. A done one is
`engine.log_uploaded` (`why`, `key`, `bytes`, `where`). Nothing reads the
copies yet — `client.py engine-log` tails the local file — and nothing
deletes them: one log a boot, tens of KB compressed.

## The server side

`seat_engine.py`: `SeatEngine` starts the JVM (classpath from the fork's
own Maven repo, `FULLPOD_SEAT_M2`; the card DB copied from the checkout's
or the image's on every boot, "The engine's files" above),
waits for the port line, restarts it if it dies (`app.py`'s watchdog);
`SeatClient` is the socket with id-matched futures. `xmage_game.py` is
the game driver: decide seats and decks, announce the game, generate
gameplans, `create_game`, then one loop per human seat (`seat_loop.py`) — `next_decision`
→ routine windows auto-passed (`bridge_protocol.should_auto_pass`,
Arena-style stops) → the rest routed to the browser through the
`DecisionRouter` → `choose_action` — and one `LLMPilot` (`pilot.py`) per
LLM seat doing the same with a model choosing among `options_for(result)`,
the very list a person sees (routine windows need no call; an illegal
answer is reprompted once with the legal list, then the safe default;
errors and a reached budget put the seat on autopilot, loudly). Undo is
`rollback`; leaving is `end_game`.

Every `next_decision` asks with `busy_ms` 1,500 and the last `busy` key it
saw. What comes back is written to the stream by `XMageGame.note_perf`:
`perf` as one `engine.perf` event (`{records: [...]}`, seats as seat ids),
and a changed `busy` as `engine.busy` (`{kind, seat, since_ms, cap_s}`, or
`{kind: null}` when it ended). Neither is a log line or a Replay step;
Health rolls `engine.perf` up (`app-health.md` "Engine perf"), a report
captures it, and the waiting bar reads `engine.busy`
(`game-runtime.md` "Who the table waits on").

## Numbers (dev box, JDK 25; Fly dev, shared-cpu-4x — 8 GB when measured, 4 GB with a 1.5 GB heap since 2026-09-18)

| | |
|---|---|
| app start → engine ready | 5 s (dev box); 20 s from a cold wake on Fly |
| idle RSS | 0.9 GB (JVM ~0.9 GB + uvicorn 62 MB); Fly container 0.93 GB |
| "Play" → first decision | 0.1–0.4 s (1.1 s on Fly) |
| a CPU game to turn 6 | 0.6–4 s |
| per game | a four-player game against three CPUs (random precons, a seat playing at random) to turn 40: live heap 170–340 MB, measured under a 768 MB ceiling (`-Xlog:gc`, G1 remark), and one ran to turn 25 under 320 MB on `pin/2026-09-24b`; one CPU think adds up to ~150 MB, the game's own bookmarks and rollback turns a few MB. With room, G1 lets garbage pile up before collecting — under the box's 1536m the same game's heap swings to ~1.1 GB and the JVM's RSS to 1.9 GB (heap committed 1.3 GB + ~0.6 GB metaspace, code and threads) — so size a box by `FULLPOD_JVM_HEAP_SEAT` plus 0.6 GB, not by the live set (2026-09-24) |
| image | 999 MB |

## Numbers under load (2026-10-03, #56, pin `b3485dc`)

`python -m fullpod_server.load --games N` (`make load GAMES=4`; `load.py`)
starts N games together on a server it spawns — uncapped, with a metrics
port — plays each as one human seat that only plays its lands against
three XMage CPU seats, to turn 40 or the game's end, and prints one fixed
table: per game the wait between one question to the human and the next;
for the box what `/metrics` said (`app-health.md` "Saturation"). Exit 0
only if every game got there with no `error` event; an `error` ends the
wait for that game at once. `--base`/`--metrics` point it at a running
box instead; `--stagger S` spaces the starts.

Dev box, the JVM and uvicorn held to four cores (`taskset -c 0-3`),
`FULLPOD_JVM_HEAP_SEAT=1536m`, starts a second apart:

| games at once | wait p50 / p90 / max (s) | thinks at their cap | JVM RSS peak | wall |
|---|---|---|---|---|
| 1 | 0.1 / 0.5 / 2.2 | 1% | 1.6 GB | 30 s |
| 2 | 0.1 / 1.2 / 9.9 | 2% | 1.9 GB | 77 s |
| 3 | 0.2 / 2.1 / 16 | 2% | 2.0 GB | 78 s |
| 4 | 0.2 / 2.2 / 15 | 2% | 2.1 GB | 85 s |
| 6 | 0.7 / 5.1 / 65 | 16% | 2.2 GB | 289 s |
| 8 | 0.7 / 3.9 / 25 | 11% | 2.3 GB | 274 s |

What it says:

- **The CPU gives out before the heap.** No run ran the 1536m heap out,
  eight games included; RSS levels off at the ceiling + ~0.7 GB, as
  "Numbers" predicts. What changes between four games and six is the
  thinks: a CPU seat's search is a thread that wants a core, so with
  more games than cores the share of thinks that run to their cap goes
  from 2% to 11–16% and a player's p90 wait doubles. Four cores carry
  four games.
- **`FULLPOD_MAX_GAMES` stays 3** (`game-runtime.md` "A full box"): Fly's
  shared-cpu-4x is slower than four of this box's cores (its engine boot
  is ~4×), so the measured four is a ceiling, not the setting. The number
  to move it by is on the box itself: `fullpod_cpu_think_timeouts_total`
  against `fullpod_cpu_thinks_total`.
- **Starting in the same instant was its own failure.** With no stagger,
  the 4- and 8-game runs each lost a game at once to a
  `ConcurrentModificationException` in `TokenRepository`: upstream fills
  it lazily with no lock, one table at a time; here every game thread's
  init asks it for the helper emblem's image. The fill is synchronized
  since `pin/2026-10-04a` (#62), and 4 and 8 games started together on a
  fresh engine all play (five runs). It was also what the first seconds
  after a promotion looked like, when every parked game resumes at once.

Known limits: one run a row, so the max column is an anecdote. The human
seat plays lands and nothing else, so it dies around turn 25–40 and the
boards stay smaller than a real late game — the think that ran a heap out
(`fa5cec13dd`) was a big board. LLM seats are not measured (model policy);
they search nothing, so they should cost the box less than a CPU seat,
which is inference, not a number.

## Building and testing

`make engine` clones the fork at the pin and builds
`mvn install -pl Mage.Player.Seat -am` into `~/.m2-fullpod-engine`
(kept apart from any other XMage build with the same coordinates),
writes the runtime classpath and the card DB. The harness (`mvn test -pl
Mage.Player.Seat`, also the fork's CI on every push): a scripted seat vs
`ComputerPlayer7` with bears and with two real commander precons, a
commander cast from the command zone and taxed, undo from turn 3, a
double-faced card as one choice, the socket round trip. Refresh onto the
next XMage release is a rebase (`engine-refresh.md`).

What of XMage's client-facing API the seat, bridge and board carry, and
what they drop, is `engine-ui-surface.md` (2026-09-18): every query kind,
option key, view field and `PlayerAction`, with a verdict and the issue
for each gap worth closing.

CI builds the engine at the pin too: `.github/workflows/browser-checks.yml`
runs `make engine`, then the Skip browser check and `make smoke` against a
server it spawns, on every change under `engine/` and nightly
(`deploy-fly.md` §12). `ci.yml` still builds no engine.

The questions a scripted game never asks have a targeted game each
(`QuestionKindsTest`, `pin/2026-10-01b`,
[#23](https://github.com/narfman0/fullpod/issues/23)): a seat with the
card in hand and the lands for it, against a CPU with nothing to do,
answers with something other than the default and the effect is
checked — piles (Fact or Fiction: the CPU separates, the seat takes pile
2 and draws exactly it), an amount (Harnessed Lightning: 2 of 3 energy
paid, the Bear dies), modes (Boros Charm: three modes and Cancel, the
second taken, the Bear indestructible) and an X cost (Blaze: X announced
with its mana bound, 3 dealt). `TriggerOrderTest` plays one trigger-order
question twice and asserts the two games list it the same way ("Golden
games" below).

## Golden games (2026-09-17)

`server/tests/goldens/<name>/` holds recorded games, one directory each:
`golden.json` (seed, format, seats and decks, the pin it was recorded on,
what it covers), the `.dck` files, `record.jsonl` (the engine record
above) and `decisions.jsonl` (every question as the seat saw it, with the
answer given). `tests/test_goldens.py` replays each one two ways on the
engine built at `engine/mage` (`FULLPOD_GOLDENS_MAGE_ROOT` points
elsewhere), from a SeatHost JVM of its own:

- **through the feeder** — the game is created with `replay_from`, the
  replay feeder answers every recorded decision, and the new engine record
  must equal the golden's event by event. The resume path, proved on every
  build.
- **through the seats** — the seats are driven from `decisions.jsonl`:
  every question must render as recorded (choices, actions, short ids,
  combat, the board) and is answered as recorded; then the record must
  match too. A missing playable, a renamed object, a changed id or a
  dropped attacker is the first differing decision, printed as a diff.
  This is the check for the class of bug the "Unknown (activate)" report
  was: the engine right, the seat's view wrong.

The compare ignores what differs between two runs of the same game by
design: the `[abc]` object refs in log lines and a permanent's `uid` (both
UUID-derived), the short id in the record's answer to an ability or mode
question (named when the question renders in a seat's game, when the
answer is written through the feeder; its `ability_index` or
`mode_index` and text are compared), the key in the record's answer to a
keyed choice (its `choice_index` and text are compared; below) and card
rules text. Every list is
compared in order, every choice with its `index`, every trigger with its
short id: two runs of the same game list them the same way
(`pin/2026-10-01b`, [#33](https://github.com/narfman0/fullpod/issues/33)).
The engine hands targets, playables and a trigger run over as hash sets
of random UUIDs; the seat sorts them by name and short id, and two of
one name with no short id yet — two tokens, two Soul Warden triggers,
which used to swap ids between re-records — by the offered list's order,
then the game's own (`Views.gameOrder`: turn order, the battlefield in
entering order, the stack, hands, graveyards, libraries, exile, the
command zone); triggers by their source's short id, then the order they
triggered. The record writes a target question's targets in short-id
order. Recorded twice on `pin/2026-10-01b`, every golden's decisions and
record came out the same; until then the compare took choices, targets
and zones as sets with the index dropped, and ignored ability ids and
indexes. Ending a game writes who "lost" depending on
which seat was waiting, so a golden stopped at a turn is trimmed of its
ending and must be a prefix of the replay's record.

`python -m fullpod_server.goldens record NAME --deck SLUG --deck SLUG
[--seed N] [--turns N] [--format duel] [--prefer CARD…]
[--offer-mana-sources]` plays the fork harness's scripted policy (keep,
the land drop, a preferred card, whatever casts, attack with everything,
block with the first pairing, first target, X for the lands it has, one
card of a pick-several, decline the rest; a question that comes round a
third time in eight is declined) and writes the golden, answering by
index the way the board does (by short id before `pin/2026-10-01b`, when
an index was a position in a hash-ordered list), so the seat replay
proves an index answer replays; `--prefer` names
cards (or an opponent, by seat name) to play or target first whenever
they are offered, which is how a golden is steered into a scenario;
`--offer-mana-sources` records the person's view, lands offered as taps
at priority. `replay [NAME…]` runs both replays from the shell; `import
GAME_DIR NAME` turns a played game into a record-only golden (no CPU
seats: their choices are not query events). Regenerating a golden is a
reviewed change — the diff says what the engine now does differently. A
golden that documents an engine bug carries `known_failures: {resume |
seats: why}` in `golden.json`: the test expects that replay to fail and
fails the day the engine is fixed, so the entry is removed with the fix.

**A scenario golden** is a small deck built so the draws can't miss, a
seed picked by running a handful, and a `--prefer` list: `satoru-ninjutsu`
(2026-09-17) is 16 basics, six Blightsteel Colossus and five Ornithopter
under Satoru Umezawa against a wall of Mountains whose commander can never
be cast, preferring Blightsteel, Ornithopter and Satoru. On seed 13 an
Ornithopter attacks unblocked on turn 7, Blightsteel ninjutsus in for it
(the engine asks which attacker to return, then Satoru's look-at-three
trigger asks what to keep and what goes to the bottom), and the wall dies
to infect: 73 decisions, the whole combo in the seat's own view. Twelve of
fourteen seeds produced it, so the deck, not the seed, carries the
scenario. Four more scenario goldens cover the question kinds the fork
harness never asks: `charms-duel` (modes and X, in the person's view:
Blaze announces X and targets the opponent, Boros Charm asks for a mode
then a target), `fact-or-fiction` (piles: the opponent's pick-several,
the caster's pile choice), `wardens-triggers` (Soul Wardens and Soul's
Attendants see bears enter: the trigger-order question, the may-gain
question, a stack of triggers) and `wardens-remembered` (the same game
with the may-gain answered "yes, always for this ability": the questions
the engine goes on answering by itself, and the resume that has to apply
the memory to stay in step — `--remember` on the recorder), and
`replacement-order` (`pin/2026-10-01d`,
[#49](https://github.com/narfman0/fullpod/issues/49): a seat of only
Llanowar Reborn, so every land drop asks which of two replacement effects
applies first — enters tapped, enters with a counter). That question is a
keyed choice whose keys are the effect's and ability's ids, new every run,
so a recorded key never matched a replay and every board-less resume of a
game that played such a card parked `diverged`. The record now writes a
keyed choice's items (`choices.items`, their texts in the order offered)
and the picked one's `choice_index` and text (`response.name`) beside the
key, and the feeder (`ReplayFeederCollector.liveKey`) answers a key the
live choice doesn't offer with the live item of that text, refs dropped,
the index breaking a tie between items of one text (`#`, "remember this
order", rides along). The offered order needed no change: the engine
builds it as a `LinkedHashMap` in the order it holds the effects, and five
replays of the golden asked it the same way. The rest of what a scripted game happens
to reach is in the three general goldens: `bears-duel` (the harness deck
against itself, duel: casts, attacks and blocks), `precon-duel` (two
precons, a library search answered wrongly then declined), `precon-pod`
(four precon seats: turn order, a removal target, discards, a pilot's
Signet with a land tapped into it — Kaalia of the Vast and Soul Snare,
whose mana prompts the script cancelled until `pin/2026-10-01a`; no
golden reaches a mana prompt since, and `AutoPayGameTest` covers it).
The JVM boots in 2 s; a feeder replay takes under a second
and a seat replay 2–3 s per golden; the file runs in 20 s.

What the scenario goldens found on their first run: a game with a modal
spell did not resume (the mode's id is new each run, and the record held
only that id) and an empty Fact or Fiction pile diverged a resume on a
double space — both fixed the same day in `pin/2026-09-17h`, the mode's
answer now recorded by position and text and replayed by content like an
ability's, which `charms-duel` proves on every run. It also found X
announced unbounded (the seat bounds it by the mana it could make) and
triggered abilities named in the order of the moment (stable since
`pin/2026-10-01b`, above). Without a built engine the engine tests skip (CI never builds one);
`make goldens` requires it — run it on every pin bump, next to `make
smoke`. What the first run found is in [#13](https://github.com/narfman0/fullpod/issues/13). A golden deck records its own golden game
the same way — `--deck` takes a golden deck slug as well as a precon one
(`golden-decks.md`).

**A typed library search only offers what's legal** (`pin/2026-09-18c`,
playtester report `7b2f2ef77e`: Worldly Tutor — "search your library for
a creature card" — offered every land in the library too, alongside
every creature). `HumanPlayer.choose`/`chooseTarget(Cards, TargetCard,
...)` (upstream XMage) never fills `PlayerQueryEvent`'s own `targets`
for this query shape — the legal subset only ever goes into
`options["possibleTargets"]`, and only when it's non-empty.
`DecisionRenderer.target()` read neither and fell back to "every card in
the searched zone is legal" whenever `e.getTargets()` was empty, which
for this query shape was always. Fixed to read `possibleTargets` first
(unchanged when it's absent, for whatever other query shape reaches this
method without ever setting it). `precon-duel` and `fact-or-fiction` had
both baked the old over-broad choice lists into their goldens (a search
and a Fact-or-fiction reveal) and needed regenerating; `worldlyTutorOnlyOffersCreatures`
(`GameHostTest`) is the regression test, with a deck built the same way
as the other harness fixtures (`worldly_tutor_forests.dck`: eight
Worldly Tutor so the harness always draws one).
