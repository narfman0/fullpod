# A game whose engine thread died says so, instead of announcing "Winner: Game is a draw"

Reported by matt on `fullpod-dev` (`fa5cec13dd`): "Game ended in a draw
mysteriously after I cast an Inferno Titan from exile (castable because
of Commune with Lava)." Expected: "It shouldn't end in a draw for no
reason." Game `3f71a2bb3b7c`, turn 28.

## What the stream says

Read end to end, the game did not end — the engine stopped being alive
and every layer above it translated that into a result:

```
[836] engine.message  matt casts Inferno Titan [189] from exile zone
[842] engine.message  matt puts Inferno Titan [189] from stack onto the Battlefield
[843] error           TimeoutError:
[844] game.resumed    from_snapshot: true      (turn 28, same seed)
[870] engine.message  matt casts Inferno Titan [189] from exile zone
[877] engine.message  matt puts Inferno Titan [189] from stack onto the Battlefield
[879] game.finished   Winner: Game is a draw   source: host
```

Inferno Titan's enter trigger ("deals 3 damage divided as you choose")
never produced a decision either time. What the player was shown for all
of that: a bare `TimeoutError:` and then a draw.

## The three defects, each fixable on its own

1. **`isOver()` is true when the game thread is merely dead.**
   `GameHost.isOver()` is `game.hasEnded() || (gameThread != null &&
   !gameThread.isAlive())`, and `finish()` then writes `game_over: true`
   plus `winner = game.getWinner()`. With the thread dead but the game
   never ended, `GameImpl.getWinner()` takes its `winnerId == null`
   branch and returns the string **"Game is a draw"**
   (`GameImpl.java:982`). A crashed engine is reported as a legitimate
   draw. The harness should say which of the two it is — the game ended,
   or the thread went away — and the seat result should carry that
   apart from `game_over`.

2. **The engine's own explanation is dropped.** `finish()` already sets
   `r["error"] = "game thread died: " + gameError` when the thread died
   with a cause, and nothing in the server ever reads it: `grep` for
   `get("error")` finds pilot, health and goldens, never `seat_loop` or
   `engine_record`. The one sentence that would have answered matt's
   "for no reason" was computed and thrown away.

3. **`getWinner()` is a sentence, not a name.**
   `emit_finished_from_host` (`engine_record.py:96`) renders
   `f"Winner: {game.display.get(winner, winner)}"`. `getWinner()`
   returns "Game is a draw" or "Player <engine username> is the
   winner" — never a bare username — so the display lookup can never
   match, and a real host-side win reads "Winner: Player You-3f71a2 is
   the winner", raw seat id and all. The engine-side `game_end` path
   (`engine_record.py:80`) does carry a plain username and is fine;
   only the host path is wrong. Either have the harness return the
   winner's seat, or parse/replace this string where it is built.

A player should see a game that broke as a game that broke, with an
offer to resume, never as a result. `docs/save-resume.md` already has
the resume; this is about what the stream says when the engine is gone.

## Then

The cause is known (engine log, 2026-09-24): the game thread died of
`java.lang.OutOfMemoryError: Java heap space` at `GameState.copy` while
the Titan's trigger was bookmarked, on the 1.5 GB heap, 43 s after a JVM
boot; the 75 s `TimeoutError` at `[843]` ten minutes earlier was the
same heap at its ceiling. That half —
`todo/engine-heap-runs-out-on-a-late-four-player-board.md` — is the
engine task. This file is what the player reads when it happens: the
harness's `error` ("game thread died: java.lang.OutOfMemoryError…") is
the one sentence that should have reached the stream.

Close `fa5cec13dd` when a broken game reads as broken; matt is waiting
on the sentence, not on the crash.
