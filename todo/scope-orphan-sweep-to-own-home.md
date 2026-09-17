# Scope the startup orphan sweep to the server's own FULLPOD_HOME

Found 2026-09-17 with the first worktree server: the startup
`sweep_orphans` SIGKILLs every `SeatHost` JVM that isn't its own child —
it killed the main checkout's engine (restarted in 7 s, no game running,
so nothing lost). Two servers on one box (`docs/multi-agent.md`) need the
sweep to kill only its own orphans: the JVM's cwd is
`$FULLPOD_HOME/engine/seat`, so match on that (or on a pid file in the
home) before killing. Test: two homes, two fake "orphan" processes, each
server sweeps only its own.
