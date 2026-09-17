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
