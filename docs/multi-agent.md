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
triage run files an issue instead of opening a PR. From 2026-09-30 it
was also to land the fix for a server-lane issue itself; its prompt
never did, and since 2026-12-04 the agent workflow below works every
issue it files, in both lanes.

What it costs: the backlog is no longer in the working tree, so reading
or writing it needs `gh` authenticated and a network (the triage run
already holds the token it used to open its PRs with); the
cross-references in `docs/` are issue links rather than greppable slugs;
and nothing was backfilled — the files deleted before the move stay only
in git history.

## The agent workflow (owner decision, 2026-12-04)

The triage diagnosed reports and filed issues, and then nothing moved
until the owner assigned each one to an agent by hand. Now an open issue
labelled `agent` is worked by `.github/workflows/agent.yml`, and the
triage labels every issue it files `agent`; the owner hands over any
other issue the same way.

One run is one issue:

1. **Fix.** An agent (`FIX_MODEL`, Opus) on the branch `agent/issue-N`
   cut from `main`, with the prompt in `.github/agent/fix.md` (and
   `fix-engine.md` for an `engine` issue): find the cause, fix it with a
   regression test it has watched fail, update the `docs/` record, pass
   `make check`, commit ending `Closes #N`, and write
   `.agent/report.md`. Giving up is allowed and commits nothing.
2. **Gate.** `.github/agent/gate.sh`, the workflow's own run of the
   checks on the commits alone (uncommitted work is stashed): `make
   check`, and for an engine fix the engine build at the new pin, the
   seat harness and the golden games. A change under `.github/` fails it.
3. **Review.** A second agent (`REVIEW_MODEL`, Opus 5.5 since
   2026-12-20, Fable before) reads the issue,
   the fixer's report, the patches (`context.sh`) and the gate log, and
   writes `.agent/review.md` starting `VERDICT: approve` or `VERDICT:
   changes` with a numbered list (`review.md` says what it must check).
4. **Land** when the gate passed and the review approves. Still where
   the agents ran, `ready.sh` rebases onto `main` and re-runs `make
   check` if `main` moved. Then, in the `finish` job (below), `land.sh`
   applies the commits to a fresh checkout of `main`: for an engine fix,
   it fast-forwards the fork's `fullpod` to the new pin and tags it
   `pin/<date>`; it fast-forwards `main`, dispatches `ci.yml` on it (a
   push with the repository token starts no workflow), and closes the
   issue. If `main` moves in the minute between the two jobs, `land.sh`
   rebases without re-running the checks and says so in the summary;
   CI on `main` runs them, and `ship.yml` ships nothing while it is red.
   A pin bump the reviewer approved lands like any other fix: the owner
   decided the reviewer may merge one, re-recorded goldens included,
   when every difference is the change the issue asks for.
5. **Otherwise** a second round: the fixer reads the review and the gate
   log and adds commits, then gate and review again. After two rounds,
   or when the fixer gave up, the issue gets `needs-owner`, the branch
   `agent/issue-N` (and the fork's, for an engine fix) is pushed for a
   person, and `ship.yml` mails the owner about it (the run itself stays
   green: a red run would be a second email). Removing `needs-owner` puts the issue back
   in the queue for the next daily run.

Every run ends with a comment on the issue: landed (the commit) or not
(why), with the report and the review folded in. They are the record,
not the alarm: the owner reads mail from `ship.yml` only ("Shipping"
below), and has GitHub's own email for this repository off. The run's artifact is
the fixer's report, the reviews and the gate and landing logs, named
file by file. The agents' transcripts (`claude-execution-output.json`)
never leave the runner: a transcript holds every command's output, and
an artifact is not masked the way a log is (#119).

**Lanes.** A server/web issue runs when it is labelled, one run per
issue, in parallel (`concurrency: agent-<N>`). Engine issues are one
queue (`agent-engine`): a run takes the oldest open one, and when it is
done dispatches the next turn — so GitHub cancelling a pending run in
the group loses nothing. The engine lane waits while the fork's
`fullpod` is not the pin (a refresh or a pin in flight). A daily run at
12:40 UTC, after the triage, is the net for anything an event missed.

**What the agents can touch** (#119). A run is two jobs
(`agent-run.yml`, which `agent.yml` calls once per issue, holding the
lane's concurrency group across both):

- `work` is where the agents run, and everything they wrote: the gate's
  `make check` runs their tests. Its repository token reads contents and
  issues and nothing more, and it is also the token the Claude Code
  action hands the agents (`github_token`). Without it the action trades
  the run's OIDC token for the Claude app's, which writes contents,
  issues and pull requests, and puts it behind a git credential helper
  and in the agent's `GH_TOKEN`; a denied tool is a prefix match, so `git
  -C . push` or a script would have got through. The only other secret
  is the subscription. Each agent step sets
  `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB`, so the agent's shell does not
  inherit the subscription token or an API key (it keeps `GH_TOKEN`,
  which is why that token must only read). The checkout has no
  credentials, the reviewer gets only reading tools and `git
  diff/log/show`, and the scripts and prompts are copied out of the tree
  before the fixer runs, so it cannot edit the gate it is judged by. No
  cache is saved from this job: a cache saved after the fixer ran would
  be restored by every workflow on `main`.
- `finish` writes: it lands, pushes the branch for the owner, comments,
  labels and dispatches. It is a fresh checkout of `main`, and takes
  from `work` only the commits, as git bundles (kept a day), the report
  files and a one-word outcome. It runs nothing the agents wrote (no
  build, no tests), its git runs with hooks off (`core.hooksPath=/dev/null`)
  and no system config, and its `HOME` is new. `ENGINE_FORK_TOKEN` is in
  this job only. `land.sh` refuses a change under `.github/` here too.

Every workflow keeps to the same shape wherever an agent runs: the job
that runs it writes nothing (the ship reviewer, the golden verdict, the
refresh resolver), every Claude Code step is pinned to a commit, is
handed its job's read-only token and sets the scrub, no workflow asks
for `id-token`, and every step that pushes runs git with hooks off.
`test_workflows.py` holds all of it, and runs `land.sh` against local
repositories with a hook planted in the checkout. A known limit: the
fixer's tests run in the same job as the reviewer, so a fixer steered
into sabotage could leave a process that tampers with the review it is
judged by; what it cannot do is push, or reach a token that writes.

**Whose words the agents read** (owner decision, 2026-12-19). Anyone
with a GitHub account can open an issue and comment on any open one, and
the issue file is the fixer's task. So `.github/agent/issue.py` writes
it from what was written inside the repository only: a comment is kept
when its author is the owner, a member or a collaborator, or the
workflow's own bot (a run's "landed" and "not landed" comments), and the
rest are left out and counted in a notice. An issue opened by anyone
else is not worked at all, labelled `agent` or not: its author can edit
the body after the label goes on, so the run comments why, adds
`needs-owner` and stops (the engine queue moves on to the next). To have
such a report fixed, the owner files an issue of their own. `ship.py`
gives its reviewer the closed issues by the same rule (an outside
issue's title and body are left out: its author can retitle it at any
time, even closed), leaves an outside issue's title out of the owner's
mail about a `needs-owner` issue (the workflow labels outsiders' issues
so), and mails the owner about an `engine-pin/*`
or `refresh/xmage_*` pull request only when its branch is in the
repository itself, since a fork can name a branch anything.
`test_workflows.py` holds the rule for both scripts.

**Cancelling a run.** The steps that label, comment and dispatch the
next engine turn run on `!cancelled()`, so a cancelled run leaves the
issue as it was. (With `always()` the first cancelled engine run handed
its issue to the owner and dispatched the next turn, whose cancel did the
same.)

**One session, no waiting.** Each fixer step is one headless Claude Code
session, which ends when the agent ends its turn. The fixer is denied the
tools that wait by ending the turn (`ScheduleWakeup`, the `Cron*` tools,
`RemoteTrigger`, `PushNotification`), and its prompt has it wait for a long
build in the foreground (`sleep`, then the log). A fixer that scheduled a
wakeup while the engine rebuilt left #106's work uncommitted, and the gate
found nothing to judge.

**Cost.** Both agents run on the owner's Claude subscription
(`CLAUDE_CODE_OAUTH_TOKEN`, from `claude setup-token`), so a run costs
subscription usage, not API spend; an engine run is the long one (the
XMage build, the harness and the goldens, up to five and a half hours).
What lands reaches the box through `ship.yml` ("Shipping" below).

## Shipping, and the one email (owner decision, 2026-12-04)

The agents filled `main` with reviewed fixes that then sat unshipped, and
the owner's inbox filled with GitHub's mail about every comment, closed
issue and red run. The owner's rule since: routine batches ship on their
own once an agent has judged the risk, and the owner gets one email, only
when a person is needed.

`.github/workflows/ship.yml` runs every two hours (`.github/ship/ship.py`),
in three jobs so the reviewer never shares a runner with a credential:
`look` gathers with the secrets, `assess` runs the reviewer with only the
subscription and a read-only token and hands back its four files, and
`finish` promotes, holds and mails from a fresh checkout and a fresh `uv
sync`, never from the tree the reviewer ran in.

1. **Look.** What `main` has that `deploy/dev` does not, and every item
   that needs the owner: an issue with `needs-owner`, the last deploy
   failed, CI failing on `main` twice (a first failure is re-run once: the
   suite has known races), an `engine-pin/*` PR left open, a release
   refresh (`refresh/xmage_*`) with conflicts, an agent run that could not
   run (an expired subscription token looks like this).
2. **Weigh.** When something waits, CI on `main` is green, no agent,
   deploy or pin run is live, and this `main` was not held before, a
   reviewer (`ASSESS_MODEL`, Opus 5.5 since 2026-12-20) reads the range, the diff, the fork
   commits, the closed issues with their fix and review comments, the box
   and the reports in progress (by id and labels, never by who filed
   them; the player's words under `untrusted_player_words`, which
   `assess.md` says are data, never instructions), against
   `.github/ship/assess.md`: ship
   reviewed fixes; hold anything that touches the deploy, the store's
   schema or stored data, sign-in, money or secrets, an upstream XMage
   refresh, unexplained re-recorded goldens, or a batch too big to place a
   regression in. It writes the verdict and, as the promote skill's §1–3,
   the changelog lines and the reports each commit fixes.
3. **Ship** on `PROMOTE: yes`, as the promote skill does by hand: `reports
   done` for each fixed report, `changelog draft` (the one call on
   `ANTHROPIC_API_KEY`), the entry committed to `main`, `deploy/dev` pushed
   and `deploy-dev.yml` dispatched (a push with the repository token starts
   no workflow), the box's build checked, and `reports close`, which mails
   each reporter their fix is live. A hold is an item; that `main` is not
   weighed again until it moves. A deploy that fails (the live-games guard
   is the usual one) leaves those reports `done` and records them in the
   state; the first run that finds the box on that `deploy/dev` or later
   (the failed deploy re-run by hand, say) closes them.
4. **Mail** (`notify`) once, through the box, when an item is new since the
   last mail, listing the new ones and the ones still open. A run with
   nothing new sends nothing. The state (what was mailed, which `main` was
   held) is `state.json` on the orphan branch `ops/state`.

The run's artifact is what needed the owner and the verdict
(`items.json`, `look.json`, `verdict.md`). What the reviewer read (the
diff, the issues, the reports in progress) is handed from `look` to
`assess` as an artifact kept a day, and `finish` deletes it.

The owner's word still works: "promote" by hand ships whatever is waiting,
held or not. What can still reach the owner besides this mail: the box's
own digest (only when something broke, `app-health.md`), the triage's
notice when the triage itself could not run, and reporters' replies.
Known limit: the mail goes through the box, so a box that is down cannot
send it; the ship run then fails, and GitHub's mail about a failed run is
the fallback only if the owner left that on.

## Lanes for the singletons

- *Engine*: one engine task at a time, in its own `engine/mage` clone and
  build; the pin bump lands with `make smoke` green. Product tasks never
  touch `engine/`.
- *Lockfiles* (`uv.lock`, `package-lock.json`): dependency changes are
  their own tiny commits, landed first.
- *The dev box*: `deploy/dev`, pushed by `ship.yml` after its risk
  review or on the owner's "promote",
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
`PORT`. Two
servers on one box leave each other's engine alone: the startup orphan
sweep kills only JVMs working under its own home (2026-09-17;
`game-runtime.md`).

## Known limits

- A claim lives in the owner's head. Two sessions given overlapping work
  will collide the ordinary way (a rebase conflict), which is the
  intended failure: loud, local, and fixable.
- Worktrees share `.git`, the stash and the engine link; an engine task
  must not use the link.
