# The seat tile shows monarch, initiative, designations, land drops per turn and who is out

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).
`PlayerView` carries these and `Views.players` drops them:

- `monarch` (`game.getMonarchId()`) and `initiative`
  (`game.getInitiativeId()`) — both common in the precons that are the
  registry today, both change hands on combat damage, and the only trace
  on our board is a log line.
- `designationNames` — city's blessing (ascend), and whatever else a
  `Designation` names.
- `landsPerTurn` next to `landsPlayed` — Azusa, Exploration, Oracle of
  Mul Daya make "1 of 3 land drops" a real number; today
  `land_drops_used` is emitted alone, and only during your own main phase.
- `hasLeft` — a seat that left or conceded. `seat.out` covers our humans;
  an AI seat that lost in a pod keeps an ordinary tile with its last life
  total. (`hasLost` is not in `PlayerView` either; the seat can read
  `Player.hasLost()` from the game, the way `commandZone` reads watchers.)

## What to build

`Views.players`: `monarch: true`, `initiative: true`, `designations:
[...]`, `land_drops: {used, per_turn}` (always, not only in main), `out:
true` for a player who has lost or left. `BoardPlayer` in
`types/board.ts` gets the fields.

Client: a crown chip and an initiative chip on the seat tile next to the
counters (`board-ui.md` "Compact seat tiles" — same row as poison/energy,
same `ctr-chip` styling so nothing new is invented); designations as a
chip with the name; `out` greys the tile with "out" where life was.
Pilot: `render_situation`'s player head line gets "monarch" /
"initiative" and the land-drop count when it is the pilot's main phase.

No engine logic; a `Views` change (fork commit + pin) and a client chip.
