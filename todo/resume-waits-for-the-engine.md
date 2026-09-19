# A resume should wait for the engine like create does, not 500 while it boots

`registry.resume` asserts the engine is running and `resume_game`
(`routes/games.py`) turns that into a 500; the create route awaits
`svc.await_engine()` first instead. Since the board now resumes itself
after a promotion (`docs/game-runtime.md` "A promotion parks live
games"), every client poll during the new box's engine boot (~45–90 s)
is a 500 that the health and error counters may read as a fault — the
client copes (it keeps asking every 3 s and says "waiting for the
engine…"), but the box's logs and the `docs/app-health.md` numbers look
worse than the truth. Make `resume` await the engine with the bound
`create` uses, and keep 503-vs-500 honest for a box that is genuinely
not coming up. Check whether pause and spectate have the same shape.
