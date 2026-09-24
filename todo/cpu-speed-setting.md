# A table can change how long its CPU opponents think, mid-game, from one "CPU speed" control

Proposal (2026-09-22), from the owner's question on report `bea1272d66`:
"Can we change the skill over time? That seems like it needs some product
enhancements." The fixed cap and the engine hooks it uses landed
(2026-09-22, `docs/engine.md` "The CPU's think", `docs/ai-opponents.md`
"Think time"): the product sends skill 1, a 3 s cap and an 8 s window
ceiling, and the engine already takes `max_think_secs` per CPU seat at
`create_game` and mid-game through `set`.
`AGENTS.md` sets the frame: play strength is not the goal, a loop that
feels good is.

## What the engine allows

- **Think cap**: `ComputerPlayer6.maxThinkTimeSecs` is per player, not
  final, has a public setter, and is read at the start of every think
  (`addActionsTimed`). A change takes effect at that CPU's next think,
  with no restart. It is set in whole seconds (`task.get(…, SECONDS)`).
- **Search depth**: `maxDepth` is per player and protected, with no
  setter upstream; the seat module's own CPU class has one
  (`SeatCpu.setMaxDepth`). `maxNodes` is a constant 5,000 that big boards never reach
  before the clock runs out.
- **Kept across the game's life**:
  - Rollback and take-back keep the live `Player` object
    (`GameState.restore` → `PlayerImpl.restore` copies only the base
    fields), so a changed cap survives them.
  - A snapshot serializes the field, but a resume adopts the players
    from the file, so the file's value would win; `adopt` re-applies the
    seat's spec (`pin/2026-09-22b`).
  - `ComputerPlayer6`'s copy constructor drops the cap (a copy gets 0 s).
    Only the live object thinks, so this is harmless; `SeatCpu`'s copy
    constructor carries it (`pin/2026-09-22b`).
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

## What the fixed cap left (measured 2026-09-22)

With skill 1, 3 s and an 8 s ceiling, a wait inside the person's own turn
is at most a few seconds, but a CPU's own turn is several windows (each
main phase, attackers, blockers, every opponent's response at each), and
late in a game one CPU ran to its 3 s cap at nearly every think: a round
of three CPU turns was still up to ~68 s (turn 27–29, 59 thinks, 21 at
the cap). A window ceiling can't see that: the person is asked (and the
server auto-passes) at nearly every step, which ends a window. So besides
the speed setting, consider a **per-turn budget** in `SeatCpu`: once a
CPU has spent N s thinking in its own turn, its remaining thinks that
turn get 1 s. The `table_window` and `cpu_think` perf records per turn
say whether it is needed on the box.

## Build

- Fork: done (`SeatCpu`, `pin/2026-09-22b`) — `create_game`
  seat `max_think_secs`, `set {seat, max_think_secs}` for a CPU seat,
  `adopt` re-applies the spec, the window ceiling (`cpu_window_secs`).
  `SeatCpu.setMaxDepth` exists but nothing on the socket reaches it yet.
- Server: `rules.cpu_speed` on `GameCreate` and the table settings;
  `POST /api/games/{id}/cpu-speed` (host only at a table), which calls
  `set` on every CPU seat and appends `rules.changed`; resume re-applies
  it.
- Web: the control in the wizard and table settings, and in the game
  menu. While a CPU is thinking (`engine.busy`), the waiting bar offers
  "Faster CPUs" in one tap.
- Docs: `docs/ai-opponents.md` (what the setting does and doesn't do),
  `docs/engine.md` (the `set` field).
