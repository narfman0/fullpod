# Working in parallel: several agents on one repo (as built, 2026-09-17)

Several agent sessions (and the owner, by hand) change this app at
the same time. This records what collided, what was decided, and the
conventions every session follows.

## What collided (measured 2026-09-17)

- Every session worked in the one checkout (`~/workspace/fullpod`) and
  committed straight to `main` as one author: up to 10 commits an hour on
  2026-09-16. Another session's uncommitted edits got swept into commits,
  `origin/main` moved under a task, and every agent was told "don't
  refactor, someone else is editing".
- `TODO.md` was in 38 of the last 60 commits — the coordination surface,
  and a prose file is the worst possible one to merge. `docs/README.md`
  and the engine pin were the next hottest.
- A fresh worktree was not runnable (no venv, no `node_modules`, no
  `web/dist`, no engine checkout), and the first worktree server's
  startup orphan sweep killed the main checkout's engine JVM.
- The box can afford parallelism: 30 GB RAM, 24 cores; the seat engine is
  one JVM at ~0.9 GB idle (`engine.md`).
- Four source files were touched by a fifth to a quarter of the 195
  commits of 2026-09-14..17 — `app.css` (52), `types.ts` (45),
  `xmage_game.py` (35), `GameView.tsx` (34) — so any two tasks met in
  them. All four were split by concern on 2026-09-17 (`server-layout.md`
  "Client" and "The game driver"): styles one file per view, protocol
  shapes one file per domain, the game view into its hooks and panels,
  the driver into the seat loop and the engine-record relay. `api.ts`
  (32) stays one file: a new route is one line and a rebase resolves it.

## Decisions (user, 2026-09-17)

1. **A worktree per agent or task.** Sessions always run in a git
   worktree (for example `claude -w <name>` → `.claude/worktrees/<name>` on branch
   `worktree-<name>`; `isolation: "worktree"` for subagents). The main
   checkout is the owner's tree for playtesting and deploys; no agent
   edits or commits in it.
2. **Each agent lands on `main` itself, conflict-free.** Finish → `git
   fetch` → rebase onto `origin/main` → `make check` → fast-forward push.
   CI runs on every push to `main`; promotion to the dev box is a
   separate push to `deploy/dev`, which an agent makes only when the
   owner says "promote" (AGENTS.md, 2026-10-01). A PR is the same recipe
   with review in the middle, used when the owner wants one.
3. **Open work is one item per task**, not one `TODO.md`. It was one
   file per task in `todo/` — git merges per file, so two agents on two
   tasks never conflict on the backlog — and is a GitHub issue since
   2026-09-29, for the same reason and one more (below). `AGENTS.md`
   holds the decisions in force and the rules; there is no index; done
   means the finishing commit closes the item (kept content becomes a
   `docs/` record).
4. **The owner de-conflicts.** Work is assigned in the prompt; there is
   no claim field. An agent works only the item it was given.

## The backlog is GitHub issues (owner decision, 2026-09-29)

Issues and beads were considered on 2026-09-17 and declined — "nothing
external, nothing to install". What changed since is that a scheduled
agent writes to the backlog: the daily triage run (`app-health.md`
"Being told") could only record a verdict as a file in this repo, so
every report it took became a branch and a pull request — for a
paragraph of prose no reviewer gates and no CI can check — which the
owner had to notice and merge. Three came and went unseen. An issue is
that paragraph with no commit, no branch and no merge, and it still
cannot collide with another agent's.

`todo/`'s 23 open files became issues #6–#28 on 2026-09-29, with the
rules carried over one for one (`AGENTS.md` "Open work"): the `#`
one-liner is the title, the body is the file, `gh issue list` is the
index, `Closes #N` in the finishing commit is the deletion, and the
labels are the whole vocabulary — `feedback`, `triage`, the report
categories (`rules` `ui` `opponent` `stuck` `idea`) and `engine`, with
GitHub's stock labels deleted so the list *is* the vocabulary.
`client.py reports take --issue N` replaced `--todo PATH`, and the
triage run files an issue instead of opening a PR. Since 2026-09-30 it
also lands the fix for a server-lane issue on `main` in the same run
(`app-health.md` "Fixing it"); engine-lane issues it only files.

What it costs: the backlog is no longer in the working tree, so reading
or writing it needs `gh` authenticated and a network (the triage run
already holds the token it used to open its PRs with); the
cross-references in `docs/` are issue links rather than greppable slugs;
and nothing was backfilled — the files deleted before the move stay only
in git history.

## Lanes for the singletons

- *Engine*: one engine task at a time, in its own `engine/mage` clone and
  build; the pin bump lands with `make smoke` green. Product tasks never
  touch `engine/`.
- *Lockfiles* (`uv.lock`, `package-lock.json`): dependency changes are
  their own tiny commits, landed first.
- *The dev box*: `deploy/dev`, pushed on the owner's "promote" only,
  serialised by the deploy job's concurrency group.
- *API spend*: a worktree server gets no `ANTHROPIC_API_KEY` unless the
  task needs LLM seats; smoke and CPU games are free.
- *Docs indexes* (`docs/README.md`, `api.md`, `configuration.md`): small,
  a rebase resolves them.

## Running a server from a worktree

Bootstrapping a worktree (venv, node_modules, dist, engine checkout) is
the owner's own tooling, outside this repo (decision 2026-09-17). What a
second server needs from the environment, by hand: own
`FULLPOD_HOME` (its card DB is copied in at every engine boot from the
checkout's built `Mage.Player.Seat/db`; only a checkout without one needs
`engine/seat/db` copied in from `~/.fullpod`);
`FULLPOD_CARD_DB`, `FULLPOD_XMAGE_CARDS`, `FULLPOD_CARDS_BULK` pointed at
`~/.fullpod`'s (read-only); `FULLPOD_MAGE_ROOT` at the main checkout's
built `engine/mage` (the pin is read from beside it, so provenance names
the engine that is running); `~/.m2-fullpod-engine` shared; a free
`PORT`; `open_signin` set through `FlagStore` in the new home. Two
servers on one box leave each other's engine alone: the startup orphan
sweep kills only JVMs working under its own home (2026-09-17;
`game-runtime.md`).

## Known limits

- A claim lives in the owner's head. Two sessions given overlapping work
  will collide the ordinary way (a rebase conflict), which is the
  intended failure: loud, local, and fixable.
- Worktrees share `.git`, the stash and the engine link; an engine task
  must not use the link.
