# Game runtime: small follow-ups (`docs/game-runtime.md`)

- Fly autostop vs a paused solo game: decided 2026-09-16 — keep
  `min_machines_running = 0`; a resumable game survives the restart
  (`docs/save-resume.md`) and only the boot wait is lost. Revisit
  (`= 1`, or a keepalive connection while `games_running > 0`) only if
  boot time becomes the complaint (`engine-boot-appcds.md`).
- Spectator link for tables (read-only stream).
- Plan tiers with their own budget caps; self-serve upgrade / payment —
  not before launch.
- (Dropped 2026-09-17 with the seat engine: `WarmPool(size=2)` — the
  pool is gone; "engine boot ~4× slower on Fly" — it is 20 s now and
  lives in `engine-boot-appcds.md`.)
