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
but presented or answered another way, on purpose unless an issue says
otherwise; **dropped** — the engine sends it, the seat or bridge doesn't
forward it; **missing** — nothing on our side. Every dropped/missing row
either names its issue or says why it stays.

## Questions (`PlayerQueryEvent.QueryType` → `DecisionRenderer` → board kind)

| Engine | Ours | Verdict |
|---|---|---|
| `ASK` (`chooseUse`, mulligan, "pass with mana floating?") | `GAME_ASK` → `confirm`; `UI.left/right.btn.text` → `yes_text`/`no_text` (venture's fork adds `yes_detail`/`no_detail`, the rooms' text); the mulligan ask carries `your_hand` | same |
| `SELECT` (priority: "Play spells and abilities", declare attackers/blockers) | `GAME_SELECT` → `priority` / `attackers` / `blockers`; playables from `canPlayObjects`, `possibleAttackers`/`possibleBlockers`, `specialButton` → "All attack"; at a pod the window carries `defenders` and the empty re-ask is `confirm` (`pin/2026-09-18q`) | same; combat is answered as a batch the seat plays out against the engine's re-asks, the per-attacker defender question included (`engine.md`) — different by design |
| `PICK_TARGET` (targets, card searches, permanents to sacrifice) | `GAME_TARGET` → `target`; legal set from `targets`, else `possibleTargets`, else the whole `cards`/`perms` list; a several-targets round carries `chosen` and `done_text` (`pin/2026-09-18f`); the re-ask after a pick a rule-modifying effect refused carries the engine's reason as `note` (`pin/2026-11-25`, `engine.md` "A refused target says why") | same; XMage's client shows the refusal in its log pane beside the prompt |
| `PICK_ABILITY` (trigger order) | `GAME_TARGET` over ability views (`target_type: ability`, rules text on each), the board's "Auto-order" — one answer, `remember: "rest"`, and the seat orders the rest of the run (`pin/2026-09-28c`, `board-ui.md` "Trigger order: Auto-order") | same; XMage's per-ability "always first/last" memory is `choose_action`'s `remember: "first" \| "last"` (`pin/2026-09-19e`, `board-ui.md` "Remembered answers"), with no board gesture for it yet |
| `CHOOSE_ABILITY` ("Choose spell or ability to play", "which mana") | `GAME_CHOOSE_ABILITY` → `choice`, one button per rule; "no" backs out (fork: null ability) | same. A permanent with two non-mana abilities is one tap then this prompt, always (`HumanPlayer.activateAbility` only skips it for a lone ability); the board renders it as buttons, not a tap-menu (`board-ui.md` known gap) |
| `CHOOSE_MODE` | `GAME_CHOOSE_ABILITY` → `choice` (XMage's client also reuses the ability picker) | same |
| `CHOOSE_CHOICE` (`Choice`: colours, creature types, replacement-effect order, numbers) | `GAME_CHOOSE_CHOICE` → `choice`; key or plain choices, `required`, each item's `card`/`id` from `hintData`, `sort`, `sub_message`, `searchable` for a long list (`pin/2026-09-18o`, `board-ui.md` "List questions"), the "remember answer" special as `remember_text` | same; answered with `remember: "answer"` (`pin/2026-09-19e`), no board gesture for it yet |
| `PLAY_MANA` | `GAME_PLAY_MANA` → `mana`; one choice per mana ability, pool buttons, Cancel, and a `special` choice per alternate payment (convoke, delve, improvise, assist — `pin/2026-09-18g`); each source carries what tapping it really adds (`produces`, the board's mana replacements applied — `pin/2026-09-23d`, `engine.md` "What a source really makes"); `AutoPay` answers most before the prompt (`engine.md`); since `pin/2026-10-15` the prompt carries `suggested` (the choices to pay with) and takes `pay` (the whole payment as one answer, `engine.md` "A payment as one answer") | same (payment itself is different by design) |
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
0", "Cards in your graveyard: 3", restriction lines) — on our board since
`pin/2026-09-18h` (`board-ui.md` "Hints"). The rest is derived by the
seat and carried as `not_playable` on the card (`engine.md` "Why an
unlit card is unlit", `pin/2026-09-19c`).

## Question options (`PlayerQueryEvent.getOptions()`)

| Key | Set by | Ours | Verdict |
|---|---|---|---|
| `UI.left.btn.text`, `UI.right.btn.text` | `chooseUse`, mulligan; "Done" on a target prompt once its minimum is met | `yes_text`/`no_text` on `ASK`; `done_text` on `GAME_TARGET` | same (`board-ui.md` "Several targets") |
| `possibleAttackers`, `possibleBlockers`, `specialButton` | combat | attacker/blocker choices, "All attack" | same |
| `possibleTargets` | card searches | the legal subset (`pin/2026-09-18c`) | same |
| `chosenTargets` | every target prompt (what is picked so far; picking one again unpicks it) | `chosen` on the decision, `chosen: true` on a re-offered choice | same |
| `targetZone` | target prompts (which zones the Swing client marks selectable) | — | dropped, not needed: our choices are explicit ids |
| `secondMessage` | `MessageToClient`: the *source's* log name under an ask/target prompt ("for Lightning Bolt") | `source: {name, id}` on asks and targets (`pin/2026-09-18n`, `board-ui.md` "Prompts name their source") | same |
| `hintText` | `MessageToClient` | — | never set anywhere in the engine; nothing to carry |
| `originalId`, `autoAnswerMessage` | asks: keys for the client's "always answer this yes/no" | `original_id` / `auto_answer_text` on the ask; a held Yes/No answers `always:yes` and the engine answers the repeats (`pin/2026-09-19e`, `board-ui.md` "Remembered answers") | same |
| `header`, `title`, `canCancel` | multi-amount | `header` → message | same (see above) |
| `queryType` | every event (the client tells PICK_ABILITY from PICK_TARGET by it) | `action_type` + `target_type: ability` | same |
| `dialog` | client-side only | — | n/a |

## `GameView`

| Field | Ours (`Views`, `DecisionRenderer.situation`) | Verdict |
|---|---|---|
| `players`, `myHand`, `canPlayObjects` (`PlayableObjectStats`) | the `board` array, in turn order from the seat itself with `turn_order` on each player (`pin/2026-09-18p`; the Swing client seats by join order, which is not the turn cycle either); hand cards flagged `playable`; playables become `priority` choices with `action` cast/land/activate/mana, the commander's `from: "command"`, a public library top's `from: "library"` (`pin/2026-09-18l`), a graveyard or exile card's `from: "graveyard" \| "exile"` with the way it is cast as `ability` and the card flagged `playable` in its zone, whoever's zone it is (`pin/2026-09-18s`; another seat's since #102) | same |
| `stack` (with `targets`, `paid`, controller; a `StackAbilityView` carries the ability's `AbilityType`) | `stack` items: id, name, source card, ability text, owner, targets, and `kind` — `spell`, `activated` or `triggered` (`pin/2026-09-28b`; what "Pass until the stack resolves" tells a response from the stack resolving, `board-ui.md` "Hold Pass") | same; `paid` is nothing to us |
| `combat` (`CombatGroupView`) | `combat` groups: attackers, blockers, blocked, defender name | same (`defenderId` → name) |
| `phase`, `step`, `turn`, `activePlayerName`, `priorityPlayerName` | the `context` string ("T7 Precombat Main/… (You) YOUR_MAIN"); who is waited on is derived from the decision stream (`waitingOn`) | different by design: everything hangs off the event stream (`AGENTS.md`) |
| `exiles` (named exile piles: "Exiled with Grafdigger's Cage") | one flat `exile` per owner | dropped; `board-ui.md` known gap, stays until it matters |
| `revealed`, `lookedAt`, `companion` | `revealed` piles on every board (`pin/2026-09-18l`, `board-ui.md` "Revealed and looked-at cards"); `looked_at` from the seat's own copy of every look, kept until its next answer of its own (`pin/2026-11-25`, `engine.md` "What a seat looked at") | `revealed` same; `looked_at` different by design: the engine clears its piles as it sends its client the view, which only a client with a window open ever sees; `companion` waits for companions at the table |
| `opponentHands` (players you control: Mindslaver), `watchedHands` (permission to see a hand) | — | missing; ours redacts by seat (`api.md`), and controlling another player is out of scope |
| `myHelperEmblems` (storm count, day/night, rad — fake sources for hints) | — | dropped; their hints ride on the rules of the cards that care |
| `special` (a special action is available: Channel's life-for-mana, Quenchable Fire's pay, and every convoke/delve during payment) | a `special` choice on the priority window or the mana prompt, answered `special` (`pin/2026-09-18g`) | same |
| `rollbackTurnsAllowed`, `priorityTime`, `bufferTime` | undo is always allowed; no clocks | different by design (`game-runtime.md` Undo; no timers) |
| `totalErrorsCount`, `totalEffectsCount`, `gameCycle` | — | dropped; debugging counters the Swing client shows in a tooltip |

## `PlayerView`

| Field | Ours | Verdict |
|---|---|---|
| `name`, `life`, `libraryCount`, `handCount`, `isActive`, `manaPool`, `counters` (poison, energy, experience) | all on the player entry | same |
| `battlefield`, `graveyard`, `exile` | same, sorted by name (graveyard order is lost — `board-ui.md`) | same |
| `commandList` (`CommanderView`, `EmblemView`, `DungeonView`, `PlaneView`) | `commanders` from the game (cast count, tax, damage dealt); `command_zone` for emblems, dungeons and planes (`pin/2026-09-18m`, `board-ui.md` "Emblems and dungeons") | same |
| `topCard` (library top revealed: Courser of Kruphix) | `top_card` on the player (`pin/2026-09-18l`) | same |
| `attachments` (auras and curses on the *player*) | `attached_to_player` on the curse (`pin/2026-09-18k`) | same |
| `monarch`, `initiative`, `designationNames` (city's blessing) | `monarch`, `initiative`, `designations` on the player (`pin/2026-09-18i`) | same (`board-ui.md` "The seat tile's table state") |
| `landsPlayed`, `landsPerTurn` | `land_drops {used, per_turn}` on every player, every window (`pin/2026-09-18i`) | same |
| `hasLeft` | `out` (left, or lost — read from the game's player) (`pin/2026-09-18i`) | same |
| `hasPriority`, `timerActive`, `priorityTime*`, `bufferTimeLeft` | derived / none | different by design |
| `passedTurn` … `passedAllTurns` (which F-key skip each player holds) | your own hold is the action bar's label; nobody else's shows | different by design: holds are server-side (`board-ui.md` Hold Pass) |
| `UserSkipPrioritySteps` (the client's "Phases" checkboxes: which empty-stack windows `HumanPlayer.priority` asks at; default the mains and the combat steps) | the seat's defaults plus Begin Combat and End Turn on either turn (`pin/2026-09-18u`), every step under full control (`pin/2026-09-19a`); the server's smart stops decide over what arrives | different by design: one fixed set and full control, no per-person checkboxes |
| `sideboard`, `helperCards`, `wins`, `winsNeeded`, `userData`, `statesSavedSize` | — | n/a: no sideboarding, single games, no Swing undo bookmark |
| `controlled`, `isHuman` | `is_you`; seat kinds come from the table | same |

## `CardView` / `PermanentView`

| Field | Ours | Verdict |
|---|---|---|
| `name`/`displayName`, `manaCostStr`, `cardTypes`, `power`/`toughness`, `loyalty`, `counters`, `isToken`, `tapped`, `summoningSickness`, `attachments`/`attachedTo`, `nameOwner`, `isCopy`, `morphed`/`manifested`, `alternateName`, `original` (→ `modified`; for a face-up permanent the viewer doesn't control, which has none, the card in the game, `pin/2026-10-06`; and `base_power`/`base_toughness` on every creature: the printed pair — a token's as created, which token art is keyed by, `pin/2026-09-19b`; a card's own since `pin/2026-09-26b`, left out on a copy, a face-down permanent or one no longer wearing the card's name, `board-ui.md` "Printed power and toughness") | `cardInfo` / `permanentInfo` | same |
| `rules` (current text **plus hints** after a `<br/><hintstart/>` line, some wrapped in `<font color=…>` or prefixed `ICON_RESTRICT`/`ICON_REQUIRE`) | `rules` (the printed markup) and `hints: [{text, kind}]` apart (`Fmt.splitRules`, `pin/2026-09-18h`); `modified` compares the rules alone | same (`board-ui.md` "Hints") |
| `damage` (marked on a creature) | `damage` (`pin/2026-09-18k`, `board-ui.md` "Permanent state") | same |
| `phasedIn` | `phased_out` | same |
| `attachedControllerDiffers` (an opponent's aura on your creature shows on *your* battlefield) | `controller` on the attachment | same |
| `flipped`, `disguised`, `cloaked`, `transformed`, `secondCardFace`, `transformable`, `mutateView`/`mutated`, `pairedCard`, `bandedCards` | `face_down` + `face_down_kind` (morph, manifest, disguise, cloak); a DFC's back face is not a second choice | dropped: flipped, mutate, pairing, banding — none in a precon yet; a `Views` line each when one is |
| `cardIcons` (X value on a stack object or permanent, commander, ring-bearer, restrictions, "has targets") | `x` on stack items and permanents; targets on stack items; commanders from the command zone; restrictions are `hints` | dropped: ring-bearer (no Lord of the Rings precon in the registry) |
| `isChoosable`, `isSelected`, `playableStats`, `canAttack`, `canBlock` | the decision's option refs mark the board (`CardMarks`); `isSelected` is `chosen` (above) | same, by another route |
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
| `USER_REQUEST_DIALOG` (rollback permission, see-hand requests, quit confirms) | rollback consent: every other human is asked and all must allow (`game-runtime.md` "Undo", 2026-09-18); no see-hand requests (hands are per seat) | same for rollback |
| `CHATMESSAGE` | the table's own chat, which the engine never sees (`game-runtime.md` "Player chat", 2026-09-19) | different by design |
| `AbilityPickerView` | `GAME_CHOOSE_ABILITY` choices | same |
| `ExileView`, `RevealedView`, `LookedAtView`, `DungeonView`, `EmblemView`, `PlaneView`, `MutateView` | see the rows above | — |

## `PlayerAction` (what the Swing client sends that isn't an answer)

| Action | Ours | Verdict |
|---|---|---|
| `PASS_PRIORITY_UNTIL_MY_NEXT_TURN` (F9), `…END_STEP_BEFORE_MY_NEXT_TURN` (F11), `…STACK_RESOLVED` (F10) | "Pass until…" holds (`my_turn`, `prev_end_step`, `stack_resolves`), answered in `seat_loop` | different by design: server-side holds over the seat's fixed stops (`board-ui.md` Hold Pass) |
| `…NEXT_TURN` (F4), `…TURN_END_STEP` (F5), `…NEXT_TURN_SKIP_STACK` (F6), `…NEXT_MAIN_PHASE` (F7), `PASS_PRIORITY_CANCEL_ALL_ACTIONS` | none | missing; the smart stops make F4/F7 nearly automatic and a hold is cancelled by tapping. Add a kind when a report asks |
| `HOLD_PRIORITY` / `UNHOLD_PRIORITY`, and `UserData.passPriorityCast/Activation` (the Swing default: pass after your own cast unless held) | the seat passes after its own cast too (`pin/2026-09-18e`); full control is the hold — `set {full_control}` turns the flags off for the seat (`game-runtime.md` "Your own cast is not a stop") | same; the hold is a mode, not a per-cast key |
| `TRIGGER_AUTO_ORDER_*`, `REQUEST_AUTO_ANSWER_*`, `RESET_AUTO_SELECT_REPLACEMENT_EFFECTS` | `choose_action`'s `remember` sends each one, `set {forget_answers}` the three resets (`pin/2026-09-19e`); `TRIGGER_AUTO_ORDER_REST` is the fork's own (`pin/2026-09-28c`): "Auto-order" as one answer, the seat ordering the rest of the run | same |
| `ROLLBACK_TURNS`, `UNDO` | `rollback` (whole turns); `take_back` (`pin/2026-09-18t`) is XMage's `UNDO`: the bookmark before the seat's last mana tap, restored while it stands — until a pass, a land drop, or a completed cast or activation, each of which resets it (`PlayerImpl.cast` / `activateAbility`), so a spell on the stack is never undone in this XMage, only backed out of mid-payment, which is our mana prompt's Cancel | same |
| `CONCEDE` | `concede` | same |
| `MANA_AUTO_PAYMENT_(RESTRICTED_)ON/OFF`, `USE_FIRST_MANA_ABILITY_ON/OFF` | `AutoPay` + `offer_mana_sources` (`engine.md`) | different by design (owner decision, 2026-09-17) |
| `REQUEST/ADD/REVOKE_PERMISSION_TO_SEE_HAND_CARDS`, `PERMISSION_REQUESTS_ALLOWED_*`, `…ROLLBACK_TURN` | rollback consent through the router (`undo:allow` / `undo:deny`); no hand permissions | same for rollback; hands are per seat (`api.md`) |
| `VIEW_LIMITED_DECK`, `VIEW_SIDEBOARD`, `CLIENT_*`, `TOGGLE_RECORD_MACRO` | none | n/a (no limited, no sideboard, macros are disabled upstream) |

## What this means

Three findings changed what a person could do at the table, not just
what they saw, and all three closed the same day: convoke and delve
could not be paid (`pin/2026-09-18g`); a multi-target prompt's "Done"
read as "Cancel" and never showed what was already picked
(`pin/2026-09-18f`); and a cast with an instant in hand cost a second
tap that XMage's own client doesn't ask for (`pin/2026-09-18e`). The
board information the engine computed and the seat left on the floor —
hints, marked damage, monarch, emblems, the revealed top card — landed
the same day as pins `h` through `m`, each a `Views` change plus a
client badge. The last of it, remembered answers, is
`pin/2026-09-19e`: the engine keeps the memory and the seat hands it the
keys, so a may-trigger is one question instead of one per creature (a
resume replays it too — `engine.md` "Remembered answers"). The Survival question itself — the
one item with no engine data behind it — is answered by deriving the
reason in the seat (`engine.md` "Why an unlit card is unlit",
`pin/2026-09-19c`).
