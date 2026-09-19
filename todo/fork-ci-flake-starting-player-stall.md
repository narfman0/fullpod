# Fork CI flake: a 60 s stall after "Select a starting player"

One run at `pin/2026-09-17b` failed: the bears harness answered the
starting-player question and then got no decision for 60 s (the game
takes 0.7 s here); the next two runs of the same code passed. Not
reproduced locally. The host now reports the game thread's state and top
frames on a timeout (`engine_stack`, `GameHost.awaitDecision`) and the
harness waits 120 s, so the next occurrence says whether the engine was
slow (a CPU seat thinking on a 2-vCPU runner) or stuck (a lost wake-up in
the HumanPlayer response window). If it is the latter, the fix is in
`waitForResponse`/`setResponse*` (the fork's response-window commit) and
belongs upstream too.

## 2026-09-19: the same stall after a rollback, three runs of six

`RollbackTest.rollbackOneTurnFromTurnThree` timed out on CI for
`pin/2026-09-18p` and twice for `pin/2026-09-18t` (a rerun included),
while `q`, `r`, `s` passed and the test takes well under a second here.
The wait that dies is the one *after* `host.rollback("You", 1)` (line
48): the engine restarts the earlier turn and no question arrives in
120 s. Neither pin touches rollback (`p` is `Views` only), so this is the
same class of stall as above, now with a second trigger: the abort that
`rollbackTurns` sends into `HumanPlayer.waitForResponse`, racing the
game thread's restart on a loaded runner. Reproduce by looping the test
under CPU load; the fix is in the response window either way. Until
then a red fork run on this test alone is not a regression — check the
failing test's name before trusting the check.
