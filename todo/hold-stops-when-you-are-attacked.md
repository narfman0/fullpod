# A "Pass until…" hold ends when you or your permanents are attacked, so the defender's window before blocks is asked

Report `faa6e83d5c` (fullpod-dev, matt, 2026-09-22, game `43cd05662a34`
at seq 715, pin `3ab59c0`):

> I passed until my turn at the beginning of my opponent's turn. The next
> time the game stopped was when my planeswalker Oko was attacked by two
> of my opponent's creatures. I wanted to use my Sensei's Top to draw a
> card and then cast some spells before damage happened, so I could save
> my Oko, but I was unable to do anything other than declare blockers.
>
> Expected: I should be able to cast spells and activate abilities of
> permanents I control during combat before I am required to declare
> blockers.

## What happened

"Pass until my turn" armed at seq 706 (Greyfax's precombat main). The
hold then passed seqs 710 and 712 (`Pass — holding for your turn`); 713
is "Inquisitor Greyfax (CPU) attacks Oko, Thief of Crowns, matt with 2
creatures", and the next question was the blockers request at 715,
still carrying `holding: "holding for your turn"`. The Declare Attackers
priority window, the only time before blocks to act with attackers
known, was one of the windows the hold passed.

That is the hold working as written (`docs/board-ui.md` "Hold Pass"): it
overrides `STOPS_THEIR_TURN`, and their Declare Attackers is one of those
stops. `PassUntil.covers` (`bridge_protocol.py`) treats any plain
priority as safe to pass on a turn-shaped hold. Without a hold the seat
would have been asked there. The engine is fine, so this is a
server-side change.

## What to build

- A turn-shaped hold (`my_turn`, `prev_end_step`) does not cover the
  opponent's Declare Attackers window when this seat, or a planeswalker
  or battle it controls, is among the defenders. That window is handed
  back as asked, like `reached`. Whether the hold then ends or stays
  armed for after combat is part of the task. Leaning: it ends, since
  being attacked is new information that changes the plan the hold was
  made for, the same argument as `stack_resolves` stopping on a new
  stack item. Record the choice in `board-ui.md`.
- The seam is what the priority result says about the current combat:
  `has_own_blocker` already reads the `combat` groups. Check whether the
  groups name each attacker's defender (player, planeswalker, battle);
  if they don't, the bridge's combat view has to add it. That would be an
  engine commit on `fullpod` and a pin bump, and a golden regen if the
  shape of the state changes.
- The attack message at 713 arrived after the held pass at 712. Confirm
  from the engine record (`server_game_events.jsonl` in the game dir)
  that the Declare Attackers window does reach the seat after attackers
  are declared. If the hold passes it before the attack is visible, the
  check has to happen somewhere else.
- A test in the style of the other `PassUntil` tests: an opponent's
  Declare Attackers with this seat as defender is not covered; with only
  another seat as defender, it still is.

## Not this

- Not a change to the unheld stops: without a hold, their Declare
  Attackers is already asked.
- Not a stop at every attack in a pod: an attack on someone else stays
  passed, which is what the hold is for.
