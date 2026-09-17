# Multiplayer: a roll-off option for who goes first, instead of one player choosing

Today the engine does what XMage always does (`GameImpl.init`, `pickChoosingPlayer`):
a random seat is picked to *choose* the starting player, and that seat gets a
`GAME_TARGET` "starting player" question (`pilot.py` answers it for pilots by
picking itself; a human sees the prompt). At a pod table that is one person
quietly deciding for everyone. Paper Commander tables roll off.

Wanted, as a game/table option (`NewGame` step and the pod table, next to
visibility; default stays the engine's):

- **Winner chooses** (as now).
- **Roll-off**: every seat rolls (d20), highest goes first, ties re-roll among
  the tied; the rolls are game-log lines everyone sees ("Alice 17, Bob 12,
  Cara 17 — Alice and Cara re-roll… Alice goes first"), so it reads as a
  moment at the table, not a hidden coin flip.
- Possibly **Random** (no prompt at all) — cheap once the above exists.

How: the engine already has `startingPlayerId` on the game (`GameImpl:1362`
only asks when it is unset); the seat host (`GameHost`) can set it before
`start` from the game's own seeded generator (`RandomUtil`, bound per game —
`docs/engine-fork.md`), so a replay reproduces the same rolls. The roll lines
go through the event stream like any log line (append-only stream rule,
`AGENTS.md`). The option travels `GameCreate` → `Config` (seat host JSON) →
`GameHost`; the pod table's host sets it for the table. That is an engine
change: one at a time, own clone, pin bump (`AGENTS.md`).
