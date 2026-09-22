# CPU opponents take up to 18 s per window each, so a 4-player game waits about a minute after every spell

Report `bea1272d66` (fullpod-dev, matt, 2026-09-22, game
`14c1083739d5`, 4-player Commander against three XMage CPU seats, turn
27, Android Chrome, pin `3ab59c0`):

> Game takes too long between actions
>
> Expected: Less time between me submitting an action and the game
> state updating and getting back to my turn

## What the capture shows

Gaps between the seat's answer and the next event, all on matt's own
T27 main phase:

| after | wait |
|---|---|
| pass (seq 934) | 59.8 s |
| pass (943) | 50.1 s |
| cast Titania, before it resolves (962 → 963) | 53.8 s |
| Titania's trigger, pass (970) | 54.9 s |
| cast Titania, first mana prompt (946) | 17.4 s |
| tap Vernal Fen (974) | 16.3 s |

## Why (as far as read)

`xmage_game.py` seats every CPU with `"skill": 6`. In
`ComputerPlayer6` that is `maxThinkTimeSecs = skill * 3` = **18 s** per
simulated decision (`task.get(maxThink, SECONDS)`). On a turn-27 board
the simulation runs to the cap, so every time the stack gets something
new each of the three opponents takes its 18 s at priority: 3 × 18 ≈ 54 s,
which matches the ~50–60 s rows. The ~16–17 s rows (a mana prompt, a
land tapped) don't fit that pattern, since a mana ability gives nobody
priority. Find out what they are before assuming: one CPU's
think, the snapshot write (`snapshot: true` rewrites `snapshot.bin` at
every top-level question), or the box being starved while three
simulations run. `server_game_events.jsonl` and the decision clock
(`docs/app-health.md`) should tell them apart.

## What to build

- **Measure first.** Per-CPU think time per window from the engine
  record for this game, and what the ~17 s gaps are. The result goes in
  this file before any change.
- **Cap the think.** A lower time cap for CPU seats, set from the server
  (the fork has `setMaxThinkTimeSecs`; the `create_game` seat's `skill`,
  or a new `max_think` field, `docs/engine.md`). Pick the number by
  playing: a few seconds per decision, so a 4-player window is well under
  ten. Weaker CPU play at a lower cap is acceptable (`AGENTS.md`: play
  strength is not the goal); a table that feels stuck is not.
- **Say who is thinking.** Check whether the waiting bar already names
  the seat the engine is waiting on. If a wait that long says only
  "Waiting for the opponent…", name the CPU. That makes the wait legible
  even after it is shorter.
- If the ~17 s rows turn out to be the snapshot write or starvation on
  the Fly box, that is its own file.

## Not this

- Not our LLM pilots, which have their own clock; these are free XMage
  CPU seats.
- Not a smarter AI.
