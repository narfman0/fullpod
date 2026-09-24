# `status --wait-quiet` gives up on its first poll, so a busy box fails the deploy at once instead of being waited for

Seen on the 2026-09-24 promotion (run 36008437752, "Live games on the
box"): two idle games, pin moving, so the job should have waited up to
15 min. It failed after one second:

```
2 game(s) running; engine on the box b1a880b5fa2c, this deploy c3a822d2dbf3
##[warning]2 live game(s) and the engine pin moves — … Waiting up to 15 min …
fullpod-dev.fly.dev: no answer from /api/status ()
##[error]live game(s) still running after 15 min …
```

The box answered the plain `status` one second earlier and three times
in a row afterwards; the miss was a blip (an `httpx` error whose `str()`
is empty — a read timeout, most likely, with the JVM busy).

## Two defects

1. `status_cmd` (`client.py`) applies the "a poll that doesn't answer is
   a blip" rule only to the polls *after* the first read: the first
   `fp.status()` is outside the loop and returns 3 on any error, even
   with `--wait-quiet` set. With `--wait-quiet` the first read is a poll
   like the others — keep asking until the deadline; only a deadline
   with no answer at all is "no answer" (exit 3).
2. `deploy-dev.yml` reads every non-zero exit of `status --wait-quiet`
   as "still playing" and prints "still running after 15 min" whether
   or not it waited. Exit 3 is "the box did not answer", which the job's
   own first step treats as "deploy without knowing"; the wait step
   should say what happened (the docs' §10 promised that a poll that
   doesn't answer is a blip).

Also: `NO_ANSWER`'s `why` was empty. Print `type(exc).__name__` when
`str(exc)` is, so the log says `ReadTimeout` and not `()`.

Test: a `status_cmd` unit test with a fake `fp.status()` that raises on
the first call and answers `games_running: 0` on the second, under
`--wait-quiet 5`, exits 0 with the quiet line. `docs/deploy-fly.md` §10
and `docs/app-health.md` "status" already describe the intended
behaviour; make them true.
