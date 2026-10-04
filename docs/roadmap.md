# Roadmap: dependency graph, blockers, and what is unblocked (2026-09-15)

Research round done; this is the working order for the autonomous run.
GitHub issues (one per task) are the backlog of record; each item below points at its
design doc. **Blocked** means "needs something from the owner"; everything
else can be built and verified locally (podman is on the dev box; docker is
not).

## Graph

```
FULLPOD_HOME + path audit + classpath w/o Maven + /healthz + /api/status + bounded shutdown + orphan sweep
   └─► Dockerfile + fly.toml + podman parity run (CPU game end-to-end in the container)
         └─► [BLOCKED: fly auth login, first deploy, secrets] ─► auto-stop tuning ─► custom domain [BLOCKED: domain]
Identity primitive (users + signed cookie)
   ├─► Magic links (paste sender) + login screen + middleware + WS check
   │     ├─► Allowlist + admin page + per-user budgets
   │     │     └─► Resend sender [BLOCKED: sending domain] ─► invite friends [BLOCKED: emails, deploy]
   └─► Tables + join codes + table WS
         └─► Multi-human driver + per-seat streams + seat-mapped WS (LAN test with 2 phones)
               └─► disconnect grace / waiting states ─► hosted pods (needs deploy + auth)
Independent:
   History tab ($ per game from the ledger) ─► Replay viewer (client-only over GET /api/games/{id}/events)
   Undo: bridge `rollback_turns` tool + auto-grant in pilot bridges (+ investigate CPU seats' consent)
   Lifecycle: abort on last websocket disconnect after grace (shared with pods), startup orphan sweep
   Save/resume route B (seed hook + replay-mode drivers) — after replay viewer
   Deckbuilder follow-ups, bracket-3 synergy weighting, per-blocker legal attackers
```

## Progress (2026-09-15, evening)

Batches 0–3 shipped (LLM-off mode; storage layer, FULLPOD_HOME, Dockerfile
+ fly.toml; accounts, magic links, allowlist, budgets, admin; tables + the
N-human driver; history, replay, undo, abandoned-game abort). `fullpod-dev`
is deployed on Fly and cold-wakes in 5 s (engine ready ≈ 60 s).
Design records for all of it are in `docs/` (see `README.md`).

**Decision (2026-09-15): no prod deploy yet.** Several days of testing on
`fullpod-dev` come first; B1–B6 below stay parked. Current work is in
the issues: app health visibility, golden opponents (brackets 2–4), and
the grouped follow-ups.

## Blocked on the owner (decisions / actions)

| # | needed | why | default if no answer |
|---|---|---|---|
| B1 | **Fly or GCP?** (see hosting-options.md) then `fly auth login` (flyctl is installed, not logged in) or a GCP project + `gcloud` (not installed) | deploy/secrets are interactive + billed; GCP adds a storage-backend milestone | Fly path; storage interface built provider-neutral |
| B2 | OK to spend ~$22/mo (4 GB) or ~$43/mo (8 GB) always-on, less with auto-stop | machine size | 4 GB shared-cpu-4x, heap 1.5 GB, auto-stop on (2026-09-18; was 8 GB) |
| B3 | domain? | custom hostname + Resend sending domain | ship on `<app>.fly.dev`, paste-link emails |
| B4 | per-user budget caps | $/day/person | $2/day, $20/month, owner uncapped |
| B5 | the invite list (emails) | allowlist | owner only until given |
| B6 | Resend account + API key (once a domain exists) | real email | paste-link mode |

For prod, B1–B3 are now `production.md`'s decisions (2026-10-04: provider-
neutral, Postgres first, Fly or GCP after the calculator); B4–B6 are in
place on `fullpod-dev`.

Nothing in B1–B6 blocks building and locally verifying the code; they
gate the deploy and the invitations only.
