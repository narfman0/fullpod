# The engine's client-facing surface, and what of it reaches the board (2026-09-18)

XMage's server hands its Swing client a fixed vocabulary: fifteen
`PlayerQueryEvent` kinds, an options map on each, a `GameView` tree of
views, and a `PlayerAction` enum for what the client sends that isn't an
answer. This is that vocabulary, item by item, against what our seat
(`Mage.Player.Seat`: `DecisionRenderer`, `Views`, `GameHost`), the bridge
(`bridge_protocol.py`) and the board (`useDecision.ts`, `DecisionPanel.tsx`,
`Board.tsx`) actually carry — read from the fork at `engine/mage.pin`
(`pin/2026-09-18c`) and the sources named. The ask behind it (owner,
2026-09-18): Survival of the Fittest with mana up and no way to learn why
it wouldn't light; the engine was right (no creature card in hand), and
neither client says so.

Verdicts: **same** — carried and used the same way; **different** — carried
but presented or answered another way, on purpose unless a `todo/` says
otherwise; **dropped** — the engine sends it, the seat or bridge doesn't
forward it; **missing** — nothing on our side. Every dropped/missing row
either names its `todo/` or says why it stays.

## Questions (`PlayerQueryEvent.QueryType` → `DecisionRenderer` → board kind)

| Engine | Ours | Verdict |
|---|---|---|
| `ASK` (`chooseUse`, mulligan, "pass with mana floating?") | `GAME_ASK` → `confirm`; `UI.left/right.btn.text` → `yes_text`/`no_text`; the mulligan ask carries `your_hand` | same |
| `SELECT` (priority: "Play spells and abilities", declare attackers/blockers) | `GAME_SELECT` → `priority` / `attackers` / `blockers`; playables from `canPlayObjects`, `possibleAttackers`/`possibleBlockers`, `specialButton` → "All attack" | same; combat is answered as a batch the seat plays out against the engine's re-asks (`engine.md`) — different by design |
| `PICK_TARGET` (targets, card searches, permanents to sacrifice) | `GAME_TARGET` → `target`; legal set from `targets`, else `possibleTargets`, else the whole `cards`/`perms` list | same for one target; a *multi*-target prompt drops `chosenTargets` and the "Done" label — `todo/multi-target-prompts-show-chosen.md` |
| `PICK_ABILITY` (trigger order) | `GAME_TARGET` over ability views (`target_type: ability`, rules text on each), the board's "Auto-order" | same; XMage's per-ability "always first/last" memory is `todo/remembered-answers.md` |
| `CHOOSE_ABILITY` ("Choose spell or ability to play", "which mana") | `GAME_CHOOSE_ABILITY` → `choice`, one button per rule; "no" backs out (fork: null ability) | same. A permanent with two non-mana abilities is one tap then this prompt, always (`HumanPlayer.activateAbility` only skips it for a lone ability); the board renders it as buttons, not a tap-menu (`board-ui.md` known gap) |
| `CHOOSE_MODE` | `GAME_CHOOSE_ABILITY` → `choice` (XMage's client also reuses the ability picker) | same |
| `CHOOSE_CHOICE` (`Choice`: colours, creature types, replacement-effect order, numbers) | `GAME_CHOOSE_CHOICE` → `choice`; key or plain choices, `required` | different: `hintData` (an item's card or object), `subMessage`, `sortData`, `searchEnabled` and the "remember answer" special are dropped — a creature-type choice is ~300 unsearchable buttons — `todo/choice-prompts-carry-cards-and-search.md` |
| `PLAY_MANA` | `GAME_PLAY_MANA` → `mana`; one choice per mana ability, pool buttons, Cancel; `AutoPay` answers most before the prompt (`engine.md`) | different by design for payment; **the "Special" answer is missing** — Convoke, Delve, Improvise and Assist are mana-payment special actions reachable only through it, so no seat can use them — `todo/special-mana-actions.md` |
| `PLAY_X_MANA` | `GAME_PLAY_XMANA` | never fired by this XMage (X is announced through `AMOUNT`); harmless |
| `AMOUNT` (X, "how many") | `GAME_GET_AMOUNT` → `amount`; X's unbounded `max` becomes `mana_available` | same |
| `MULTI_AMOUNT` (Selvala's colours, damage assignment, counters) | `GAME_GET_MULTI_AMOUNT` → `multi_amount`, per-item bounds, `header` as the message | same; `canCancel` is only ever true for the cheat-lands dialog, `title` is the window title |
| `CHOOSE_PILE` | `GAME_CHOOSE_PILE` → `pile` | same; the engine has exactly two piles |
| `PERSONAL_MESSAGE` (`informPlayer`) | `[System] …` in `recent_chat` → seat-scoped `engine.message` | same |
| `DRAFT_PICK_CARD`, `TOURNAMENT_CONSTRUCT` | ignored | n/a (no drafts) |

The "why is this unlit" question has no engine answer in either client:
`canActivate` yields an `ActivationStatus` (yes/no plus the permitting
object). What both have is the rules **hints**
(`CardUtil.getCardRulesWithAdditionalInfo`: "Creatures on the battlefield:
0", "Cards in your graveyard: 3", restriction lines) — and those reach our
board mangled, see `CardView.rules` below. Deriving the obvious reasons is
`todo/unlit-card-reasons.md`.

## Question options (`PlayerQueryEvent.getOptions()`)

| Key | Set by | Ours | Verdict |
|---|---|---|---|
| `UI.left.btn.text`, `UI.right.btn.text` | `chooseUse`, mulligan; "Done" on a target prompt once its minimum is met | `yes_text`/`no_text` on `ASK` only | dropped on targets: the board says "Cancel" where the engine says "Done" — `todo/multi-target-prompts-show-chosen.md` |
| `possibleAttackers`, `possibleBlockers`, `specialButton` | combat | attacker/blocker choices, "All attack" | same |
| `possibleTargets` | card searches | the legal subset (`pin/2026-09-18c`) | same |
| `chosenTargets` | every target prompt (what is picked so far; picking one again unpicks it) | — | dropped — `todo/multi-target-prompts-show-chosen.md` |
| `targetZone` | target prompts (which zones the Swing client marks selectable) | — | dropped, not needed: our choices are explicit ids |
| `secondMessage` | `MessageToClient`: the *source's* log name under an ask/target prompt ("for Lightning Bolt") | — | dropped — `todo/prompts-name-their-source.md` |
| `hintText` | `MessageToClient` | — | never set anywhere in the engine; nothing to carry |
| `originalId`, `autoAnswerMessage` | asks: keys for the client's "always answer this yes/no" | — | dropped — `todo/remembered-answers.md` |
| `header`, `title`, `canCancel` | multi-amount | `header` → message | same (see above) |
| `queryType` | every event (the client tells PICK_ABILITY from PICK_TARGET by it) | `action_type` + `target_type: ability` | same |
| `dialog` | client-side only | — | n/a |

## `GameView`

| Field | Ours (`Views`, `DecisionRenderer.situation`) | Verdict |
|---|---|---|
| `players`, `myHand`, `canPlayObjects` (`PlayableObjectStats`) | the `board` array; hand cards flagged `playable`; playables become `priority` choices with `action` cast/land/activate/mana, the commander's `from: "command"` | same. Playables from the top of a library (Courser, Bolas's Citadel) fall into the "not in any view" branch and are labelled `activate` — fixed by carrying `topCard`, `todo/revealed-and-looked-at-cards.md` |
| `stack` (with `targets`, `paid`, controller) | `stack` items: id, name, source card, ability text, owner, targets | same; `paid` is nothing to us |
| `combat` (`CombatGroupView`) | `combat` groups: attackers, blockers, blocked, defender name | same (`defenderId` → name) |
| `phase`, `step`, `turn`, `activePlayerName`, `priorityPlayerName` | the `context` string ("T7 Precombat Main/… (You) YOUR_MAIN"); who is waited on is derived from the decision stream (`waitingOn`) | different by design: everything hangs off the event stream (`AGENTS.md`) |
| `exiles` (named exile piles: "Exiled with Grafdigger's Cage") | one flat `exile` per owner | dropped; `board-ui.md` known gap, stays until it matters |
| `revealed`, `lookedAt`, `companion` | — | missing — `todo/revealed-and-looked-at-cards.md` |
| `opponentHands` (players you control: Mindslaver), `watchedHands` (permission to see a hand) | — | missing; ours redacts by seat (`api.md`), and controlling another player is out of scope |
| `myHelperEmblems` (storm count, day/night, rad — fake sources for hints) | — | dropped; their hints ride on the rules of the cards that care |
| `special` (a special action is available: Channel's life-for-mana, Quenchable Fire's pay, and every convoke/delve during payment) | — | dropped — `todo/special-mana-actions.md` |
| `rollbackTurnsAllowed`, `priorityTime`, `bufferTime` | undo is always allowed; no clocks | different by design (`game-runtime.md` Undo; no timers) |
| `totalErrorsCount`, `totalEffectsCount`, `gameCycle` | — | dropped; debugging counters the Swing client shows in a tooltip |

## `PlayerView`

| Field | Ours | Verdict |
|---|---|---|
| `name`, `life`, `libraryCount`, `handCount`, `isActive`, `manaPool`, `counters` (poison, energy, experience) | all on the player entry | same |
| `battlefield`, `graveyard`, `exile` | same, sorted by name (graveyard order is lost — `board-ui.md`) | same |
| `commandList` (`CommanderView`, `EmblemView`, `DungeonView`, `PlaneView`) | `commanders` only, from the game (cast count, tax, damage dealt) | dropped: emblems, dungeons, planes — `todo/command-zone-emblems-and-dungeons.md` |
| `topCard` (library top revealed: Courser of Kruphix) | — | missing — `todo/revealed-and-looked-at-cards.md` |
| `attachments` (auras and curses on the *player*) | the curse sits on its controller's battlefield with no `attached_to` | dropped — `todo/permanent-state-the-board-drops.md` |
| `monarch`, `initiative`, `designationNames` (city's blessing) | — | missing — `todo/seat-tile-monarch-initiative.md` |
| `landsPlayed`, `landsPerTurn` | `land_drops_used`, only in your own main phase | dropped: the per-turn allowance (Azusa) — same todo |
| `hasLeft` | — (`seat.out` covers our humans; an AI seat that lost keeps its tile) | dropped — same todo |
| `hasPriority`, `timerActive`, `priorityTime*`, `bufferTimeLeft` | derived / none | different by design |
| `passedTurn` … `passedAllTurns` (which F-key skip each player holds) | your own hold is the action bar's label; nobody else's shows | different by design: holds are server-side (`board-ui.md` Hold Pass) |
| `sideboard`, `helperCards`, `wins`, `winsNeeded`, `userData`, `statesSavedSize` | — | n/a: no sideboarding, single games, no Swing undo bookmark |
| `controlled`, `isHuman` | `is_you`; seat kinds come from the table | same |

## `CardView` / `PermanentView`

| Field | Ours | Verdict |
|---|---|---|
| `name`/`displayName`, `manaCostStr`, `cardTypes`, `power`/`toughness`, `loyalty`, `counters`, `isToken`, `tapped`, `summoningSickness`, `attachments`/`attachedTo`, `nameOwner`, `isCopy`, `morphed`/`manifested`, `alternateName`, `original` (→ `modified`) | `cardInfo` / `permanentInfo` | same |
| `rules` (current text **plus hints** after a `<br/><hintstart/>` line, some wrapped in `<font color=…>` or prefixed `ICON_RESTRICT`/`ICON_REQUIRE`) | passed through as written (`Fmt.rules`) | dropped in effect: `RulesText` renders only `<i>`/`<b>`/`<br>`, so the marker and font tags show as literal text, and because `original` is built without the game, any hinted permanent reads as `modified` — `todo/rules-hints-as-their-own-field.md` |
| `damage` (marked on a creature) | — | dropped — `todo/permanent-state-the-board-drops.md` |
| `phasedIn` | — (a phased-out permanent looks normal) | dropped — same todo |
| `attachedControllerDiffers` (an opponent's aura on your creature shows on *your* battlefield) | — | dropped — same todo |
| `flipped`, `disguised`, `cloaked`, `transformed`, `secondCardFace`, `transformable`, `mutateView`/`mutated`, `pairedCard`, `bandedCards` | `face_down` covers morph and manifest; a DFC's back face is not a second choice | dropped: disguise/cloak (face-down with ward) and the rest — same todo, low |
| `cardIcons` (X value on a stack object or permanent, commander, ring-bearer, restrictions, "has targets") | targets on stack items; commanders from the command zone | dropped: the chosen X on a stack item, ring-bearer — same todo |
| `isChoosable`, `isSelected`, `playableStats`, `canAttack`, `canBlock` | the decision's option refs mark the board (`CardMarks`) | same, by another route; `isSelected` is `chosenTargets` (above) |
| `defense`, `startingDefense` (battles) | — | dropped; no battle in a precon yet |
| `color`, `subTypes`, `superTypes`, `rarity`, `manaValue`, `frameStyle`, image fields, split-card halves | the client reads printed data by name from the card index; tokens by name | different by design (Scryfall data client-side; no engine images) |
| `hideInfo`, `controlledByOwner`, `zone`, `rotate`, `inViewerOnly` | — | n/a (Swing rendering) |

## Other views and callbacks

| Engine | Ours | Verdict |
|---|---|---|
| `GAME_UPDATE`, `GAME_UPDATE_AND_INFORM` (a fresh `GameView` on every change) | `board.state` with every decision result, and a 2 s `state` poll for a seat that is out | different by design; a change between two of your questions shows with the next one |
| `GAME_INFORM_PERSONAL` | seat-scoped `engine.message` | same |
| `GAME_ERROR` (`TableEvent.ERROR`) | not forwarded; the engine's own `informPlayers("Auto-restored to … due game error")` reaches the log | dropped, covered |
| `TableEvent.STATUS` (turn banner with life totals) | `turn_change` from the record | dropped, covered |
| `END_GAME_INFO` / `GameEndView` | `game.finished` with the winner from the host's result | different by design |
| `USER_REQUEST_DIALOG` (rollback permission, see-hand requests, quit confirms) | none: `rollback` is one seat's call and rolls the whole table back | dropped — `todo/undo-asks-the-table.md` |
| `CHATMESSAGE` | none | `todo/player-chat.md` |
| `AbilityPickerView` | `GAME_CHOOSE_ABILITY` choices | same |
| `ExileView`, `RevealedView`, `LookedAtView`, `DungeonView`, `EmblemView`, `PlaneView`, `MutateView` | see the rows above | — |

## `PlayerAction` (what the Swing client sends that isn't an answer)

| Action | Ours | Verdict |
|---|---|---|
| `PASS_PRIORITY_UNTIL_MY_NEXT_TURN` (F9), `…END_STEP_BEFORE_MY_NEXT_TURN` (F11), `…STACK_RESOLVED` (F10) | "Pass until…" holds (`my_turn`, `prev_end_step`, `stack_resolves`), answered in `seat_loop` | different by design: server-side holds over the seat's fixed stops (`board-ui.md` Hold Pass) |
| `…NEXT_TURN` (F4), `…TURN_END_STEP` (F5), `…NEXT_TURN_SKIP_STACK` (F6), `…NEXT_MAIN_PHASE` (F7), `PASS_PRIORITY_CANCEL_ALL_ACTIONS` | none | missing; the smart stops make F4/F7 nearly automatic and a hold is cancelled by tapping. Add a kind when a report asks |
| `HOLD_PRIORITY` / `UNHOLD_PRIORITY`, and `UserData.passPriorityCast/Activation` (the Swing default: pass after your own cast unless held) | the seat passes after its own cast too (`pin/2026-09-18e`); full control is the hold — `set {full_control}` turns the flags off for the seat (`game-runtime.md` "Your own cast is not a stop") | same; the hold is a mode, not a per-cast key |
| `TRIGGER_AUTO_ORDER_*`, `REQUEST_AUTO_ANSWER_*`, `RESET_AUTO_SELECT_REPLACEMENT_EFFECTS` | "Auto-order" answers one run of prompts; nothing is remembered | missing — `todo/remembered-answers.md` |
| `ROLLBACK_TURNS`, `UNDO` | `rollback` (whole turns). XMage's `UNDO` restores the bookmark taken when a cast started, i.e. "un-tap what I tapped for this"; our mana prompt's Cancel is the same back-out | same in effect |
| `CONCEDE` | `concede` | same |
| `MANA_AUTO_PAYMENT_(RESTRICTED_)ON/OFF`, `USE_FIRST_MANA_ABILITY_ON/OFF` | `AutoPay` + `offer_mana_sources` (`engine.md`) | different by design (owner decision, 2026-09-17) |
| `REQUEST/ADD/REVOKE_PERMISSION_TO_SEE_HAND_CARDS`, `PERMISSION_REQUESTS_ALLOWED_*`, `…ROLLBACK_TURN` | none | missing: hands are per seat (`api.md`); rollback consent is `todo/undo-asks-the-table.md` |
| `VIEW_LIMITED_DECK`, `VIEW_SIDEBOARD`, `CLIENT_*`, `TOGGLE_RECORD_MACRO` | none | n/a (no limited, no sideboard, macros are disabled upstream) |

## What this means

Three findings changed what a person can do at the table, not just what
they see: convoke and delve cannot be paid (`special-mana-actions`); a
multi-target prompt's "Done" reads as "Cancel" and never shows what is
already picked (`multi-target-prompts-show-chosen`); and a cast with an
instant in hand cost a second tap that XMage's own client doesn't ask
for (closed the same day, `pin/2026-09-18e`). The rest is board information the engine
already computes and the seat leaves on the floor — hints, marked damage,
monarch, emblems, the revealed top card — each its own small `Views`
change plus a client badge. The Survival question itself
(`unlit-card-reasons`) is the one item with no engine data behind it.
