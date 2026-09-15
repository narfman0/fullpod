# Roadmap: dependency graph, blockers, and what is unblocked (2026-09-15)

Research round done; this is the working order for the autonomous run.
`TODO.md` stays the backlog of record; each item below points at its
design doc. **Blocked** means "needs something from the owner"; everything
else can be built and verified locally (podman is on the dev box; docker is
not).

## Graph

```
FULLPOD_HOME + path audit + classpath w/o Maven + /healthz + /api/status + bounded shutdown + orphan sweep
   └─► Dockerfile + fly.toml + podman parity run (CPU game end-to-end in the container)
         └─► [BLOCKED: fly auth login, first deploy, secrets] ─► auto-stop tuning ─► custom domain [BLOCKED: domain]
Identity primitive (users + signed cookie; auth=off implicit owner; anon cookie)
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

## Progress (2026-09-15)

Done: Batch 0 (LLM-off mode), Batch 1 (storage layer SQLite/Postgres,
FULLPOD_HOME, hygiene, Dockerfile + fly.toml, podman-verified image),
Batch 2 (accounts/magic links/allowlist/budgets/admin; tables + N-human
driver + per-seat websocket + disconnect grace), Batch 3 (history + replay,
undo, abandoned-game abort). Remaining: Batch 4 quality follow-ups and
save/resume route B; deploy stays blocked on B1.

## Unblocked now (in order)

1. Prod hygiene set (deploy-fly.md §5–6 step 1).
2. Dockerfile / fly.toml / podman run; measure time-to-first-decision under
   `--cpus 4 --memory 8g`; fix what breaks (fonts, Xvfb, heaps).
3. Identity primitive → magic links (paste) → allowlist/admin/budgets
   (soft-launch-auth.md). Verify locally with `FULLPOD_AUTH=on`.
4. Tables → multi-human driver → LAN test (multiplayer-pods.md).
5. History tab + replay viewer; undo; lifecycle leftovers.

## Blocked on the owner (decisions / actions)

| # | needed | why | default if no answer |
|---|---|---|---|
| B1 | **Fly or GCP?** (see hosting-options.md) then `fly auth login` (flyctl is installed, not logged in) or a GCP project + `gcloud` (not installed) | deploy/secrets are interactive + billed; GCP adds a storage-backend milestone | Fly path; storage interface built provider-neutral |
| B2 | OK to spend ~$22/mo (4 GB) or ~$43/mo (8 GB) always-on, less with auto-stop | machine size | 8 GB shared-cpu-4x, auto-stop on |
| B3 | domain? | custom hostname + Resend sending domain | ship on `<app>.fly.dev`, paste-link emails |
| B4 | per-user budget caps | $/day/person | $2/day, $20/month, owner uncapped |
| B5 | the invite list (emails) | allowlist | owner only until given |
| B6 | Resend account + API key (once a domain exists) | real email | paste-link mode |

Nothing in B1–B6 blocks building and locally verifying the code; they
gate the deploy and the invitations only.
