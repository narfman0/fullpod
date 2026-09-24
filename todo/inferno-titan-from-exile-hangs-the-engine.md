# Inferno Titan cast from exile hangs the engine on its enter trigger, twice in the same game

From matt's report `fa5cec13dd` on `fullpod-dev` (game `3f71a2bb3b7c`,
turn 28). He cast Inferno Titan from exile — castable that turn because
of Commune with Lava — and the enter trigger's target choice never
arrived. Engine pin `b1a880b5fa2c`, XMage 1.4.61.

## What happened

Twice, either side of a resume from the saved board:

```
engine.message  matt casts Inferno Titan [189] from exile zone
engine.message  matt puts Inferno Titan [189] from stack onto the Battlefield
error           TimeoutError:          ← the driver crashed here, seq 843
game.resumed    from_snapshot: true
…the same two lines again…
game.finished   Winner: Game is a draw (source: host)
```

No `decision.requested` for "Whenever Inferno Titan enters or attacks,
it deals 3 damage divided as you choose among one, two, or three
targets" on either pass. The second pass ended with the game thread
dead, which is what the draw really was (`todo/a-dead-engine-thread-is-not-a-draw.md`).

## Where it is not

`TimeoutError: ` with an empty message is `asyncio.TimeoutError` from
`XMageGame.next_decision`, whose RPC deadline is `DECISION_WAIT_MS / 1000
+ 15` = 75 s (`xmage_game.py:710-721`), surfaced by `_run_driver`
(`game.py:672-680`), which then re-raises and kills the whole game task.

That is **not** the engine being slow to decide: `GameHost.awaitDecision`
always returns inside its own `timeout_ms` (60 s), with `timed_out: true`
and an `engine_stack` naming where the game thread is
(`GameHost.java:395-424`) — the diagnostic
`todo/fork-ci-flake-starting-player-stall.md` added for exactly this
question. Here the RPC never came back at all, so the wedge is below
`awaitDecision`: the seat host's dispatch thread, the JSON-RPC
transport, or the game thread holding `seat.lock` while something else
blocks. `engine_stack` never reached the stream, so the first job is to
get a stack out of a hung call rather than only out of a timed-out wait.

## Reproducing

The other game in the queue (`c1198c87af91`, report `1b5b03b189`) cast
Inferno Titan on turn 28 too and the same trigger asked its targets
normally, so "Inferno Titan enters" alone is not enough. Differences
worth starting from: that one entered with haste off Rhythm of the Wild
and was cast from hand; this one was cast **from exile** (Commune with
Lava) and the crash came right after the permanent hit the battlefield.
A golden that casts a divided-damage creature from an exile-cast effect
is the shape to try (`docs/golden-decks.md`); the engine record for
`3f71a2bb3b7c` (`server_game_events.jsonl` in the game dir) has the
real sequence.

Engine work: own `engine/mage` clone, one change at a time, pin and tag
per AGENTS.md. Fly keeps only ~100 log lines, so the JVM's own log from
that night is gone — the game stream and the engine record are the
evidence.
