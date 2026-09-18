# Sweep XMage's client-facing API against what our seat, bridge and board actually carry, and list every gap

Owner ask (2026-09-18), after the Survival of the Fittest investigation:
"do a full sweep of the sort of engine-ui api xmage exposes to see if
there are any other gaps or things we handle differently". The
motivating case was not a bug — Survival of the Fittest (`{G}, Discard a
creature card: …`) wasn't offered on game `614abc8c5690` T10 because the
hand held no creature card, so the engine correctly left it out of
`getPlayableObjects` — but the person had mana up and no way to learn
*why* the card wouldn't light. XMage's own client doesn't explain it
either, which is exactly the kind of "same as XMage / different from
XMage / missing entirely" call this sweep is for.

This is an investigation, not a fix: the deliverable is a gap table in
`docs/engine.md` (or a new `docs/engine-ui-surface.md` it links) plus
one `todo/` file per gap worth closing, each small enough to hand out.
Don't fix things along the way beyond one-line renderer omissions.

## What to compare

XMage's side — everything its server hands its Swing client, read from
the fork at `engine/mage.pin` (`Mage.Common`, `Mage`, `Mage.Server`,
`Mage.Client` for how each is *used*):

- `mage.interfaces.callback.ClientCallbackMethod`: the GAME_* dialogs
  (ASK, SELECT, TARGET, CHOOSE_ABILITY, CHOOSE_PILE, CHOOSE_CHOICE,
  PLAY_MANA, PLAY_XMANA, GET_AMOUNT, GET_MULTI_AMOUNT), the update
  kinds (GAME_UPDATE, GAME_UPDATE_AND_INFORM, GAME_INFORM_PERSONAL,
  GAME_ERROR), USER_REQUEST_DIALOG, END_GAME_INFO, and what
  `GameClientMessage` carries for each (options map: `possibleAttackers`,
  `possibleBlockers`, `specialButton`, `UI.left.btn.text` and friends,
  `targetZone`, `chosenTargets`, `choosable`/`selectable` id sets).
- `mage.game.events.PlayerQueryEvent.QueryType` (ASK, CHOOSE_CHOICE,
  CHOOSE_ABILITY, CHOOSE_MODE, PICK_TARGET, PICK_ABILITY, SELECT,
  PLAY_MANA, PLAY_X_MANA, AMOUNT, MULTI_AMOUNT, DRAFT_PICK_CARD,
  TOURNAMENT_CONSTRUCT, CHOOSE_PILE, PERSONAL_MESSAGE — 15, two of them
  not for a game) and the event's own fields (`abilities`, `perms`,
  `choices`, `targets`, `cards`, `min`/`max`, `options`): check every
  kind against what `DecisionRenderer` does with it and which of its
  fields it drops.
- `mage.view.*`: `GameView` (players, myHand, `canPlayObjects` with
  `PlayableObjectStats`, opponent/watched hands, stack, exiles,
  revealed, lookedAt, companion, combat, phase/step, active/priority
  player, `special`, `rollbackTurnsAllowed`), `PlayerView` (counters —
  energy/poison/experience —, `hasPriority`, `hasLeft`, mana pool,
  sideboard, `helperCards`, `topCard`, command list, attachments,
  `statesSavedSize`, the passed-until flags F4–F11, monarch,
  initiative, designations, `landsPlayed`/`landsPerTurn`), `CardView` /
  `PermanentView` (rules incl. hints, `playableStats`, `isChoosable`,
  `isSelected`, `canAttack`/`canBlock`, damage, `attachments`,
  `mutateView`, faces, `pairedCard`, `bandedCards`, `copy`,
  `manifested`/`morphed`, `controlledByOpponent` marks…),
  `StackAbilityView`, `CombatGroupView`, `ExileView` (named exile
  piles), `RevealedView`/`LookedAtView`, `DungeonView`, `EmblemView`,
  `PlaneView`, `GameEndView`.
- `mage.constants.PlayerAction` in full — what the Swing client sends
  that isn't a query answer: the PASS_PRIORITY_UNTIL_* family (F4/F5/
  F6/F8/F9/F11, `…SKIP_STACK`, `…CANCEL_ALL_ACTIONS`), the
  TRIGGER_AUTO_ORDER_* modes (ability/name first/last, reset), ROLLBACK_
  TURNS / UNDO, CONCEDE, MANA_AUTO_PAYMENT_(RESTRICTED_)ON/OFF,
  USE_FIRST_MANA_ABILITY_ON/OFF, RESET_AUTO_SELECT_REPLACEMENT_EFFECTS,
  the see-hand and rollback permission handshakes — plus `holdPriority`
  and `UserRequestMessage` buttons.

Ours — what actually reaches the browser and the pilots:

- `Mage.Player.Seat`: `DecisionRenderer` (each query kind → JSON),
  `Views` (which view fields are serialised), `AutoPay`, `Seat`/
  `SeatPlayer` (which `Player` methods are implemented vs. inherited
  from `PlayerImpl`), `GameHost` (the actions the app can call).
- `server/src/fullpod_server/bridge_protocol.py` (`decision_meta`,
  `options_for`, `_choice_ref`), `events.py` (event shapes),
  `decisions.py`, `seat_loop.py` (STOPS_* auto-pass vs. XMage's F-keys).
- `web/src/game/useDecision.ts`, `DecisionPanel.tsx`, `Board.tsx`,
  `StackView.tsx`, `types/` — what the board can show and tap.

## Output shape

One row per XMage-side item: **same** (we carry it and use it the same
way), **different** (we carry it but present or answer it differently —
say how and whether on purpose; `docs/` should already justify the
deliberate ones), **dropped** (the engine sends it, the seat/bridge
doesn't forward it), **missing** (nothing on our side at all). For each
"different"/"dropped"/"missing" row, either a one-line reason it stays
that way or a `todo/` file.

Known candidates to confirm, not assume:

- No reason for an unlit card (the Survival case). The engine has no
  reasons either (`canActivate` yields an `ActivationStatus`: yes/no
  plus the approving object, never why), but the seat could
  derive the obvious ones the way `notTargetable` does for hexproof:
  an unpayable non-mana cost (discard/sacrifice/exile-from-graveyard
  with nothing that qualifies), timing (sorcery-speed at instant
  speed, no priority), already-tapped `{T}` sources, one-per-turn
  limits. Surfaced in the card sheet / hover peek as "Can't activate
  now: …", never as a control.
- Player counters beyond life (poison, energy, experience), monarch,
  initiative, designations, lands played this turn — `PlayerView` has
  them; check `Views`.
- Named exile piles, revealed and looked-at cards (`RevealedView`,
  `LookedAtView`), the top card of a library when it's public, the
  `helperCards` zone — the seat renders exile as one pile.
- `PlayableObjectStats.getPlayableAbilityNames` vs. our single
  `activate` choice: a permanent with two non-mana abilities reaches
  the person as one tap, then the engine's own "Choose spell or ability
  to play" (`GAME_CHOOSE_ABILITY`) — the sweep should say whether that
  second prompt always arrives and reads well (this game's Sylvan
  Safekeeper shows it does), and whether PICK_ABILITY/CHOOSE_MODE are
  distinguished.
- `special` / `specialButton` / the `UI.*.btn.text` options: which
  engine buttons ("All attack", "Done", "Cancel", the {X} "Ok") we
  label ourselves and which we drop.
- Rollback (`rollbackTurnsAllowed`, `statesSavedSize`) vs. our
  event-stream undo (`docs/save-resume.md`): deliberately different;
  record it as such.
- PLAY_X_MANA and the {X} announcement (`docs/engine.md` says `max` is
  `mana_available`); MULTI_AMOUNT's per-item bounds; CHOOSE_PILE with
  more than two piles.
- `GAME_INFORM_PERSONAL` / `GAME_ERROR`: whether personal engine
  messages and engine errors reach the person or only the log.
- Watchers: XMage's `watchedHands`/permission-to-see-hand; ours redacts
  by seat (`docs/api.md`).
