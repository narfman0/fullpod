# Each identical trigger on a held stack costs every CPU a full 3 s think, so 29 Scute Swarm landfalls are three minutes of waiting

Report `a374dd040c` (matt, 2026-09-27, game `97c0f41ad854`, T31): "I have
29 Scute Swarms on the battlefield and the ability to play 4 lands this
turn. Each one results in a large stack (1st land = 29 scute triggers,
2nd land = ~60 triggers, etc.)." Expected: "It would be nice if the
engine would query AI for duplicate triggers only once so that I'm not
waiting 3 seconds for each trigger."

## What the capture shows

The reporter armed "Pass until the stack resolves" and the hold did its
job: 17 held passes in the window, one per trigger, with no question in
between. Each trigger still took 6.0 s to resolve. The perf records say
where the time went: 40 `cpu_think` records, every one AI-1 or AI-3,
every one `timed_out: true` at `cap_s: 3` (stack 24 down to 4,
permanents 83+, ~330 nodes, depth 4), and `table_window` 6,000–6,002 ms
each. So a Scute Swarm landfall resolves, two CPUs each simulate for the
full 3 s, both pass, the next resolves. 29 triggers ≈ 3 min; the second
land's ~60 ≈ 6 min — the rules-correct exponential the reporter is
paying for in CPU time, not in game actions.

## Why the existing limits don't catch it

- The **window ceiling** (`docs/engine.md` "The CPU's think":
  `cpu_window_secs` 8) resets "when a seat is asked". A held pass *is* the
  seat being asked and answered — the server answers `no` for it
  (`seat_loop.py`, `hold.covers` → `game.answer`) — so every trigger
  starts a fresh window and two 3 s thinks never reach 8 s. The ceiling
  was designed for the CPUs' own turns, where the person is asked at
  every step anyway.
- The **think** is the same question every time: priority, the top of the
  stack a Scute Swarm landfall trigger identical to the one this CPU just
  passed on, the board one 1/1 token bigger. `ComputerPlayer7` simulates
  from scratch (`addActionsTimed`) and the clock, not the tree, ends it.
- `todo/cpu-speed-setting.md` (a Quick/Normal/Patient cap) is the blunt
  lever and helps everywhere, but 1 s × 2 CPUs × 60 triggers is still two
  minutes: it does not fix this shape.

## Fix (engine lane; SeatCpu in the seat module, `docs/engine.md`)

1. **A held pass does not reset the window.** The server marks the answer
   it gives on the hold's behalf (`choose_action {…, held: true}`, or the
   engine treats an answer that arrives within a few ms of the question as
   automated) and the ceiling keeps counting across the run: after 8 s of
   CPU thinking, each think gets 1 s. Same run: ~2 s a trigger instead
   of 6. Small server part in `seat_loop.py`; `bridge_protocol.py` for
   the field.
2. **Ask once (the reporter's words).** A memo in `SeatCpu`: when a
   priority think's stack top is a triggered ability with the same rule
   text and controller as the one this CPU last passed on, and its own
   position hasn't changed (hand size, untapped mana, playable count),
   pass without simulating and log a `cpu_think` with `ms: 0, memo:
   true`. Key it conservatively: an opponent's identical trigger, same
   step, nothing new of its own to do.

Do (1) first — it needs no judgement about what "the same question" is —
and measure whether (2) is still worth it on the box.

Lane: engine (serial, own `engine/mage` clone, pin bump), with the small
server part.

## Verify

Seat harness (`Mage.Player.Seat` tests): a CPU seat facing N identical
triggers of another seat under a hold; count `cpu_think` records and
their `ms` — per-trigger time falls to the ceiling's floor after 8 s
(1), or to ~0 after the first (2). On the box: the `cpu_think` and
`table_window` perf records per trigger on a Scute Swarm turn
(`/#replay/97c0f41ad854?at=1960&pov=You` is the reporter's).
