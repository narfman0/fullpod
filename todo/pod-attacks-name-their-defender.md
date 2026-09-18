# Pod attacks name their defender: the batch carries who each attacker attacks, and the confirm re-ask reads "Done"

Found by the engine-vs-product pass (2026-09-18), proved with a scratch
four-seat bears game recorded through the seat host (`goldens record`,
commander format, seed 3, 24 turns). With two or more opponents,
`HumanPlayer.selectDefender` fires a `PICK_TARGET` ("Select a player,
planeswalker, or battle to attack") after every attacker, and
`selectDefenderForAllAttack` fires one for "All attack".
`GameHost.answerFromBatch` knows ATTACKER, BLOCKER, BLOCK_TARGET and
CONFIRM steps and nothing about a defender, so that question falls
through to `seat.batch.clear()` plus a "[System] Combat declaration
interrupted: …" line, and the person gets it as a plain target prompt.
What the record shows for "Attack with everything" (seat P4, three
opponents):

| seq | the engine asks | the board offers |
|---|---|---|
| 147 | Select attackers | "Everything" |
| 148 | Select a player, planeswalker, or battle to attack (P1 / P2 / P3) | tap a seat tile |
| 149 | Select attackers again — no choices, `already_attacking: [Grizzly Bears]` | "Everything", which the seat rejects (`no 'all attack' option right now`); "No attacks", which is the confirm |

One creature at a time is 2N+1 prompts for N attackers, an
"interrupted" log line each, and a "No attacks" button that means
"done". Every game with two or more AI seats hits this on every attack.
No golden covers it: `precon-pod` never declares an attack.

## What to build

- **Seat**: a DEFENDER step in the batch. `attackers=` takes
  `p1>P2,p3>P3` (attacker `>` defender short id or seat name; a bare
  `p1` means "the one defender, or ask"); `all>P2` for everything at one
  seat. `answerFromBatch` answers the defender `PICK_TARGET` for the
  attacker just sent from the step, and treats the empty re-ask after
  the last attacker as the confirm it already treats it as. A defender
  prompt with no matching step is still the person's (a goaded creature
  that can't attack the chosen seat, `creaturesForcedToAttack`).
- **Renderer**: the attackers window carries `defenders: [{id, name,
  kind: player|planeswalker|battle}]` (from `game.getCombat().getDefenders()`)
  and, per attacker, the subset it may attack when the engine restricts
  it. The confirm re-ask (attackers key present, list empty, something
  already attacking) is flagged `confirm: true`.
- **Bridge**: `atk:p1>P2,p3>P3` option ids; `options_for` drops
  `atk:all` on the confirm re-ask and labels its "no" as "Done" (the id
  stays `no` for pilots and replays); `label_for_choice` says "Attack P2
  with Bears, P3 with Elves".
- **Client**: after the creatures are picked, tapping a seat tile (or a
  planeswalker) assigns the selection to it; a second selection can go
  to another seat; with exactly one legal defender nothing is asked. The
  action bar says "Now tap who they attack". The confirm re-ask shows a
  single "Done" button.
- **Pilot**: the model sees the defenders in the attackers question and
  answers `atk:p1>P2`; `routine` never touches it.
- **Goldens**: a `pod-attacks` scenario golden — bears in four seats,
  attacks split across two defenders — so the flow is replayed on every
  engine build. Record the design in `docs/engine.md` (batch combat) and
  `docs/board-ui.md`; fix the `SELECT` row in `docs/engine-ui-surface.md`,
  which calls combat "same".
