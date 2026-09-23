# A table can change how long its CPU opponents think, mid-game, from one "CPU speed" control

Proposal (2026-09-22), from the owner's question on report `bea1272d66`:
"Can we change the skill over time? That seems like it needs some product
enhancements." It follows `todo/cpu-think-time-at-a-pod.md`, which
lowers the fixed cap and adds the engine hooks this proposal uses.
`AGENTS.md` sets the frame: play strength is not the goal, a loop that
feels good is.

## What the engine allows

- **Think cap**: `ComputerPlayer6.maxThinkTimeSecs` is per player, not
  final, has a public setter, and is read at the start of every think
  (`addActionsTimed`). A change takes effect at that CPU's next think,
  with no restart. It is set in whole seconds (`task.get(…, SECONDS)`).
- **Search depth**: `maxDepth` is per player and protected, with no
  setter. A setter on the seat module's own CPU class (`SeatCpu`,
  `todo/cpu-think-time-at-a-pod.md` step 2) exposes it without editing
  upstream. `maxNodes` is a constant 5,000 that big boards never reach
  before the clock runs out.
- **Kept across the game's life**:
  - Rollback and take-back keep the live `Player` object
    (`GameState.restore` → `PlayerImpl.restore` copies only the base
    fields), so a changed cap survives them.
  - A snapshot serializes the field, but a resume adopts the players
    from the file, so the file's value wins unless `adopt` re-applies the
    current setting. It must.
  - `ComputerPlayer6`'s copy constructor drops the cap (a copy gets 0 s).
    Only the live object thinks, so this is harmless, but `SeatCpu`'s copy
    constructor should carry it.
- **Shared across games**: the simulation pool (5 threads) and the node
  counter are static in the JVM. A per-seat cap is per seat, but a busy
  box still queues thinks, and time spent in the queue counts against
  the cap.

So yes: the cap can change at any point in a game, cheaply. Depth needs
one setter on the fork.

## Shapes considered

1. **A "CPU speed" setting per table**: Quick (2 s a think), Normal
   (4 s), Patient (8 s). Set in the wizard or table settings, changeable
   mid-game from the game menu. The server sends
   `set {seat, max_think_secs}` for each CPU seat. The setting is stored
   in the game's rules and recorded as an event, so a resume re-applies
   it and Replay shows when it changed.
2. **An automatic budget** in `SeatCpu`: each think's cap is
   `clamp(window_budget − spent_in_this_window, 1 s, table cap) /
   CPUs still to act`, which shrinks by itself as the board grows or
   when several CPUs act in one window. Nothing for the person to learn,
   but a wait they can't predict or change.
3. **A per-table wait budget**: like 2, across a whole turn cycle. It
   bounds the worst case best, and is the hardest to make feel fair
   ("why did it play badly this turn?").
4. **Difficulty presets** (Easy/Normal/Hard mapping to depth and cap):
   what XMage's own client offers, but it sells play strength, which is
   not the goal now. The label promises something we don't tune.
5. **Stronger as the game goes on** (skill rising with turns): backwards
   for us. Late game is where thinks are expensive and waits long.

## Recommendation

Shape 1, labelled as speed, not difficulty, with **Quick as the
default**, plus a fixed per-window ceiling in the engine as the safety
net from shape 2. The ceiling is not a setting: once a window has spent
N s (e.g. 8) in CPU thinks, the remaining CPUs in it get 1 s. One control
people understand ("my opponents take too long" → Quick), changeable the
moment the table feels slow, and a table can never stall for a minute
whatever it is set to. Revisit shape 2 as the default only if the perf
records (`engine.perf`) show Quick windows still over ~10 s on the box.

## Build

- Fork (with `SeatCpu`): `create_game` seat `max_think_secs`; `set`
  resolves CPU seats as well as human ones (today `seat(args)` resolves
  only human seats) and accepts `max_think_secs`; `adopt` re-applies
  the spec; the window ceiling in `SeatCpu.addActionsTimed` from a
  per-game "spent this window" counter that resets when priority
  returns to a human seat.
- Server: `rules.cpu_speed` on `GameCreate` and the table settings;
  `POST /api/games/{id}/cpu-speed` (host only at a table), which calls
  `set` on every CPU seat and appends `rules.changed`; resume re-applies
  it.
- Web: the control in the wizard and table settings, and in the game
  menu. While a CPU is thinking (`engine.busy`), the waiting bar offers
  "Faster CPUs" in one tap.
- Docs: `docs/ai-opponents.md` (what the setting does and doesn't do),
  `docs/engine.md` (the `set` field).
