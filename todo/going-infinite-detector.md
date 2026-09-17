# Going infinite: detect a loop that has already won, or let the player end the game without clicking through it

Winning with an infinite combo today means clicking through every
iteration by hand — hundreds of priority passes, triggers and targets for
a result that was decided the moment the loop closed. Paper solves this
with the shortcut rule (CR 727: demonstrate the loop, name a number);
Arena and XMage's own client don't, and neither do we. This is an
investigation first: find out what is cheap and what is real work, then
split whatever is worth building into its own files.

## What exists

- The engine's seat protocol has `concede` (`docs/engine.md`), but the
  app never sends it: `seat_engine.py` only names it in a docstring, no
  `def concede`, no route, no button. The only exit is **Leave**
  (`DELETE /api/games/{id}` → `end_game`), which aborts the game — no
  winner, nothing in History that says who was ahead, and at a table it
  ends the game for everyone.
- Smart stops and the server-side auto-pass (`docs/game-runtime.md`)
  already skip windows where the human can't act; they don't help when
  the loop *is* the human's actions.
- Nothing recognises repetition. The event stream (append-only, seq'd)
  is the right place to look for it.

## Questions to answer

1. **Cheapest useful thing: a real forfeit.** Plumb `concede` through
   (`seat_engine.py` → driver → `POST /api/games/{id}/concede` → a
   Concede button next to Leave, with a confirm). Concede is per seat:
   the game continues for the rest of the pod, the record shows a
   result, and a solo player who has clearly lost to a loop has a way
   out that isn't "abort". Also the inverse: **an LLM pilot should be
   able to concede** when its position is hopeless — does the pilot's
   choice schema allow it, and would Haiku use it sensibly (or
   ragequit)? Probably a gated option: only offered when the engine
   says the seat is at ≤ N life facing lethal, or after K loop
   iterations (below).
2. **Detecting the loop.** Candidates, in order of effort:
   - *Same-state repetition*: hash the relevant board (permanents +
     tapped/counters, stack, life, hand sizes, graveyard sizes) at each
     priority pass; if the same hash recurs with only one seat acting
     between recurrences and some monotone counter (a life total, a
     token count, storm count) moving, that seat is looping. XMage
     already has `game.getState()` hashing for its AI simulations —
     check whether `GameState` copy/hash on the fork is cheap enough to
     run per decision, or whether a summary hash on our side of the
     protocol (from the `state` payload) is enough.
   - *Repeated action sequence*: on our side, the driver sees the
     human's `choose_action`s; N identical (card, target, mode)
     sequences in a row with no opponent action in between is a loop
     regardless of board state. Much simpler; misses loops with varying
     targets.
   - *Engine-side*: XMage has an infinite-loop guard for the *AI*
     (`ComputerPlayer` simulation depth) but nothing for human play. Is
     there anything in `Mage.Player.Seat`'s `GameHost` where "the last
     50 decisions came from seat X and the stack never emptied for an
     opponent" is easy to observe? Engine changes are one at a time
     and take their own clone — note but don't start.
3. **What to do once detected.** Options, not exclusive:
   - Offer the looping player a **"Repeat ×N"** — the driver replays
     the recorded action sequence N times (or until it stops being
     legal / an opponent responds). This is the paper shortcut. Needs
     the loop to be a pure function of the recorded choices; the engine
     still runs every iteration (rules stay in the engine — design
     rule), we just stop asking. Cost: N iterations of engine time,
     zero LLM calls if opponents auto-pass.
   - Offer the *opponents* a concede prompt ("X is looping; concede?").
     For LLM pilots this is a one-shot Haiku call with the loop
     summary; for humans a banner.
   - Just a banner to the looping player: "Looks like you've gone
     infinite — Repeat ×100 / Concede offered to opponents / keep
     clicking." Cheapest way to learn whether detection fires on real
     games before building the actions.
4. **Undo interaction.** A Repeat ×N is one giant action; one click of
   Undo rolls back the turn (`pin/2026-09-17r`), which covers it.
   Confirm the event stream stays coherent (one `repeat` event with the
   count, or N sets of real events? Replays and the log want the real
   events; the log UI wants them collapsed — `docs/replay-notation.md`).
5. **False positives.** "Cast, opponent responds, resolve" twice in a
   row is not a loop; neither is attacking with the same creature every
   turn. The turn boundary and "an opponent did something" reset the
   detector; see what else does in a few logged games.

## Deliverable

A short write-up in this file's replacement (a `docs/` record if
anything ships, or a split into `todo/concede-button.md` and
`todo/loop-detector.md` with the chosen approach), plus the measurements
that decide it: how many decisions a typical solo game takes, how many a
known combo win takes on the current client, and whether the
same-state hash is cheap per decision.
