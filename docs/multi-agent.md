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
   seat harness and the golden games, contained (below). A change that
   reaches outside what an agent may change fails it
   (`.github/agent/scope.sh`: anything under `.github/`, `.claude/`,
   `.agents/`, `.cursor/`, `.gemini/`, `.codex/` or `.opencode/`, a
   `.mcp.json`, `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `HERMES.md`,
   `.hermes.md`, `GEMINI.md`, `.cursorrules`, `.windsurfrules`,
   `opencode.json`, `.vscode/tasks.json` or `.envrc` (#131), the same
   configuration in any directory below the root; what builds and deploys the image, `deploy.sh`,
   `Dockerfile*`, `.dockerignore`, `fly*.toml` and
   `engine/setup-engine.sh`; `engine/mage.pin` outside the engine lane; a
   new path `main`'s `.gitignore` ignores, such as `.agent/`, `.venv/`,
   `node_modules/` or `.env`; any symlink or submodule; judged with
   renames off). It fails closed (#129): both ends must be commits, the
   fix must descend from the `main` the run started from (`pick`'s
   `base`, which every check compares against), and a git error refuses.
3. **Review.** A second agent (`REVIEW_MODEL`, Opus 5.5 since
   2026-12-20, Fable before), in a job of its own that never ran or
   checked out the fix, reads the issue,
   the fixer's report, the patches (`context.sh`) and the gate log, and
   writes `.agent/review.md` starting `VERDICT: approve` or `VERDICT:
   changes` with a numbered list (`review.md` says what it must check).
   An engine fix that moves the pin is read with the fork commits up to
   that pin or not at all: without an `engine.bundle` that ends at the
   new pin it is out of scope, and the fork commit it read is the job's
   `engine_head`, the only one `land.sh` moves the fork to (#131).
4. **Land** when the gate passed and the review approves. The `recheck`
   job puts the approved commit on today's `main` (`ready.sh`) and runs
   `make check` on it, always: the gate ran in the fixer's own job, so
   its result is the fixer's word (#129). Then, in the `finish` job
   (below), `land.sh` takes the commit the review approved and rebases it
   onto `main` in a clone of its own: for an engine fix,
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

**What the agents can touch** (#119, #124). A run is jobs
(`agent-run.yml`, which `agent.yml` calls once per issue, holding the
lane's concurrency group across all of them), so that what an agent
wrote never shares a runner with a credential that writes, or with a
step whose word is trusted:

- `pick` reads the issue, the pin and the `main` the run starts from,
  before anything an agent wrote exists; every later job goes by its
  outputs.
- A fix job (`agent-fix.yml`, once per round) is where the fixer runs
  and its tests with it (the gate's `make check`). Its repository token
  reads contents and nothing more, and it is also the token the Claude
  Code action hands the agent (`github_token`). Without it the action
  trades the run's OIDC token for the Claude app's, which writes
  contents, issues and pull requests, and puts it behind a git
  credential helper and in the agent's `GH_TOKEN`; a denied tool is a
  prefix match, so `git -C . push` or a script would have got through.
  The only other secret is the subscription. The fixer's Write tool and
  its tests run as the runner's user and could rewrite anything the job
  owns, a later step's script or output included, so this job is trusted
  for nothing: it hands on git bundles of the commits (kept a day), the
  report and the gate log, and its outputs only say whether there were
  commits and whether the fixer ran. Round 2 starts on a fresh runner
  from round 1's bundles and review, and only when round 1's review job
  found its commits in scope (`in_scope`, below): the fixer starts in
  those commits, so a `.mcp.json` or `.claude/` hook among them would run
  beside the subscription token (#127). It judges them again on objects
  before it checks them out, and takes the issue, the review and round
  1's report only after the checkout, so a file round 1 forced into
  `.agent/` cannot replace them (#129). The job restores no cache (a
  cache is whatever a job on `main` last saved under its key;
  `engine-refresh.md` "Caches"), so an engine fix's Maven fetches every
  jar.
- Before the fixer starts, nothing whose code nobody here read runs
  outside a sandbox (#129), and after it, nothing that runs in its tree
  does either (#131). `uv sync`, `npm ci` (with no install
  scripts) and the engine build at `main`'s pin (upstream's code, which
  the daily refresh lands with no person reading it) run through
  `.github/agent/contain.sh`: bubblewrap with its own PID namespace, so
  every process the build forked is gone when it ends (one left behind
  could read the Claude process's environment, same user); the whole
  filesystem read-only but the build's own directories, so it cannot
  write `~/.claude` (settings the action merges), `$RUNNER_TEMP` (the
  job's scripts, `GITHUB_ENV`), the action's code or a `.git` (hooks and
  config the git steps after it would run); a private `/tmp` and `/run`,
  so no Docker or D-Bus socket; and no new privileges, so no `sudo`. The
  engine build must leave the fork's tracked files as they were, and
  `~/.claude` is removed right before the action. On a runner
  (2026-12-21) each of those writes was refused, Docker was unreachable,
  a daemon the build started did not survive it, and the installs and
  the engine build worked. After the fixer the tree is its to have
  written, its `.git/config` included (the Edit tool reaches it), so the
  gate and the bundling run through `contain.sh --tree`: the whole
  workspace writable (its own `.git` only for the gate, whose `git
  stash` writes it: `--tree --git`; #133), still nothing left running
  when they end, and still no `~/.claude` or `$RUNNER_TEMP`. In there `$RUNNER_TEMP` and
  `$TMPDIR` name the sandbox's own `/tmp`, and a runner file command
  (`$GITHUB_OUTPUT`, the summary, `GITHUB_ENV`) outside the directories it
  may write is `/dev/null`: the gate's result comes out through a file of
  its own, in the one shape it may have. On a runner (2026-12-21) `make
  check` passed that way, and so did `engine-pin.yml`'s engine build,
  seat harness and golden games. uv's cache
  directory is named before the fixer runs, since a `uv.toml` it wrote
  would otherwise choose a directory the gate may write.
- A review job (`agent-review.yml`) is a fresh runner with a checkout of
  the `main` the fix was cut from. The bundle becomes a branch that is
  never checked out (a `.claude/` in the fix would be the reviewer's
  settings and hooks), `context.sh` makes the patches from it, and the
  reviewer reads them with only reading tools and `git diff/log/show`,
  and may write `.agent/review.md` alone. It judges the commits' scope
  on objects (`scope.sh`, the fork's too) and says so as `in_scope`; an
  out-of-scope change is never `ok`. Its `ok` and the commit it read are
  what may land. Artifacts reach it under `$RUNNER_TEMP`, never in its
  tree: the fix artifact is the fixer's to shape (its job ran the
  fixer's code before the upload), so in `.agent/` it could replace the
  issue the review judges against or be a directory holding a
  `CLAUDE.md` (#127). `take.sh` brings in each file only as a regular
  file, its tail when it is over the size cap, and only when its sha256
  is the one the job that wrote it gave as an output, which no other job
  can set (#129): the issue's is `pick`'s, the report's and the gate
  log's the fix job's, the review's the review job's. The fix job takes
  its inputs the same way, and so does `finish` for every file it quotes
  in a comment.
- `recheck` runs `make check` on the approved commit rebased onto
  today's `main`, whether or not `main` moved; it runs the fix's code, so
  its result can stop a landing and never start one. It restores no
  cache: it is the one run of the checks no agent touched. It holds no
  token at all: `main` is its checkout's own `origin/main`, and the
  installs and `make check` run contained like the gate (#131: `ready.sh`
  unset the token it had fetched with, but its own process environment,
  readable from `/proc`, kept it), with the tree's `.git` read-only, and
  `ready.sh` writes its logs to `$RUNNER_TEMP/recheck`, outside the tree
  the checks could put a link in (#133).
- `finish` writes: it lands, pushes the branch for the owner, comments,
  labels and dispatches. It is a fresh checkout of `main`; it copies its
  scripts out of that checkout before it downloads anything and runs
  only those copies. It takes each artifact by its exact name (never a
  pattern, which an artifact some job of the run made could match)
  through `artifact.py` (below), and `land.sh` judges the commits on git objects
  (`scope.sh`, against `pick`'s `base`, so an orphan history is refused
  before a hand-off as well as before a land), then rebases them in a
  clone of its own under a
  temporary directory, so nothing a bundle carries is ever written where
  a later step runs. It runs nothing the agents wrote (no build, no
  tests), its git runs with hooks off (`core.hooksPath=/dev/null`) and
  no system config, and its `HOME` is new. `ENGINE_FORK_TOKEN` is in this
  job only; an engine fix's fork commits are held to the same scope
  before anything is pushed to the fork, whose own `.github/` runs with
  its secrets. The hand-off pushes nothing that reaches outside its
  scope. The issue's comment comes after the push it points at, and
  carries the fixer's and reviewer's words only when they hold nothing
  shaped like a token (`tokens.sh`: `sk-ant-`, GitHub's token prefixes,
  an `x-access-token` URL), since a comment is not masked the way a log
  is.

**Artifacts** (#131). Any job that ran untrusted code before a
JavaScript action (an upload, a setup action's post step) could have
left a process that reads that action's environment, whose
`ACTIONS_RUNTIME_TOKEN` makes and replaces the run's artifacts; and
`download-artifact` v4.3.0, which every job used, unpacked
`x/../../land.sh` outside its path (it bundles unzip-stream 0.3.1, which
strips only a leading `../`). So an artifact could put a script over the
one `finish` runs with the write tokens, or settings into `~/.claude`
before an agent. Three things answer it. Every job that holds a secret
or a write token takes artifacts through `.github/agent/artifact.py`
(`gh api` for the run's artifact of that exact name, its zip checked
against the digest GitHub recorded, and refused when GitHub recorded
none (#133), then Python's `zipfile`): every
entry is judged before anything is written, and one that is absolute,
holds a backslash, has an empty, `.` or `..` part, is a symlink or is
not a plain file or directory, or a zip of more than 2 GiB unpacked,
leaves nothing behind. Such jobs hold `actions: read` for it. The one job
that holds no secret (`recheck`) uses `download-artifact` v8.0.2, whose
unzip-stream 0.3.4 rewrites every `..` part (both checked in the
bundles' code, and on a runner). And the jobs where untrusted code runs
before an action run it contained (`contain.sh`): the fix job's gate and
bundling, `recheck`'s installs and checks, `engine-pin.yml`'s build,
harness and goldens, the refresh's build, harness and bundling, and
everything the resolver's job runs in the fork's clone after it.
`~/.claude` is removed right before every agent step.

**Root, the checkout's post step, and links** (#133, proved on a runner
2026-12-21). Contained code could still reach outside in three ways.
- **Root.** The runner's user had passwordless `sudo` and was in the
  `docker` group, so any process of a job, contained or not, could read
  `Runner.Worker`'s memory (`/proc/<pid>/mem`), where every secret of the
  job stays until it ends. On a runner, `sudo` read it. So `sandbox.sh`,
  which every job that runs an agent or code nobody read calls before
  either, ends with root gone for the rest of the job: Docker stopped and
  its socket removed, the setuid bit off every program where programs
  live (`sudo` among them), the sudoers rules emptied, Yama's ptrace scope
  at least 1. It fails the job if `sudo -n true` still works. On a runner
  after it, `sudo`, `sudo cat /proc/<pid>/mem`, Docker, `pkexec`, `su`
  and a system `systemd-run` were all refused. Reading the worker's
  memory as the runner's user was refused too: it is the step's
  ancestor, not its child. Contained builds, the uv install, the agent's
  sandboxed shell and uploads all still worked. No step after
  `sandbox.sh` uses `sudo` or Docker.
- **The checkout's post step.** `actions/checkout`'s post step runs `git
  submodule foreach` in the workspace with no sandbox and
  `ACTIONS_RUNTIME_TOKEN` in its environment. A `core.fsmonitor` that the
  fixer's Edit tool, the resolver's, or a `--tree` build wrote into
  `.git/config` ran there: three times on a runner. Every job that runs
  untrusted code in its tree (the fix job, `recheck`, the pin `build`,
  the refresh and the resolver) does three things. It sets
  `core.fsmonitor=false` and `core.hooksPath=/dev/null` for every git it
  runs (job-level `GIT_CONFIG_*`, which reached the post step on the
  runner). `contain.sh --tree` keeps the workspace's own `.git`
  read-only (nested clones stay writable). And its last step, `if:
  always()`, removes the workspace's `.git`, so the post step finds no
  repository and runs nothing.
- **Links in uploads.** `upload-artifact` follows symlinks, outside any
  sandbox. A link to `/proc/self/environ` (the upload action's own
  environment) or to any file the runner's user can read would land in
  an artifact anyone can download once the repository is public. So, in
  those jobs, every upload of a path contained code could write waits
  for `.github/agent/no-links.sh`, which refuses a link at or above the
  path, a link under it, or anything that is not a file or a directory.
  The upload's `if:` names that step's outcome. On a runner a planted
  link stopped the upload.

**The agent's shell** (#124, proved on a runner 2026-12-21). Every
Claude Code step sets `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB`, which runs
each shell command in bubblewrap, in its own PID namespace, with the
subscription token, an API key and the runner's own tokens
(`ACTIONS_RUNTIME_TOKEN`, `ACTIONS_ID_TOKEN_REQUEST_TOKEN`) scrubbed from
its environment; it keeps `GH_TOKEN`, which is why that token must only
read. `ubuntu-latest` has `bwrap` but not `socat`, and AppArmor there
refuses the user namespace bwrap needs, and the pinned action installs
both only when `allowed_non_write_users` is set, which no workflow here
sets. Without them every shell command the agent tries is refused and
the step still ends `success`, having done nothing. So every job readies
the sandbox first (`.github/agent/sandbox.sh`: install `bubblewrap` and
`socat`, allow the namespace, and fail the job unless a sandbox
starts). Every agent but the fixer names the shell commands it needs
(no `find`, `sed`, `cat` or bare `git`/`mvn`/`gh api`), none may pass
`--output` (with it `git diff`, `log` and `show` write a file; #131),
and none may read `/proc`, where the action's own environment is.

Every workflow keeps to the same shape wherever an agent runs: the job
that runs it writes nothing (the ship reviewer, the golden verdict, the
refresh resolver), every action is pinned to a commit (first-party
ones too; `oracle.yml` signs in to ghcr.io with the docker CLI, not a
login action), every Claude Code step is handed its job's read-only
token, sets the scrub, runs in the sandbox and loads user settings only,
no workflow asks for `id-token`, every workflow names its permissions
and no checkout keeps a credential, inputs and outputs reach a shell
only through `env:`, every step that pushes runs git with hooks off,
and no cache crosses from where untrusted code ran to where a secret is
or to a job that decides what lands (`engine-refresh.md` "Caches").
`test_workflows.py` holds all of it, and runs `land.sh` against local
repositories with a hook planted in the checkout and the #124 bypass (a
rename out of `.github/` behind a `.github` symlink) in the bundle.
Known limits: the gate's result is the fix job's own word, so a fixer
steered into sabotage could forge it; the reviewer reads the gate log
and the change itself, `recheck` runs `make check` again where no agent
ran, and what the fixer cannot forge is the review (nor its scope
check). `recheck` does not re-run an engine fix's seat harness and
golden games. A job that runs untrusted code can still reach the
runner's cache and artifact token outside the agent's sandbox while it
runs, beside the setup actions that ran before it: it can save a cache
under a key no job has yet, which only `browser-checks.yml`, whose
result is a badge, would restore; and it can make or replace an artifact
of its own run, which is why every artifact is unpacked so that no entry
lands outside its directory, every file another job reads or quotes is
checked against the digest its own job gave, and a fix artifact is never
more than two files read as data. The fixer's sandboxed shell can write `$RUNNER_TEMP` (proved on
a runner), so the rest of its job is its to shape; that job holds no
token after the Fix step and nothing downstream trusts it.

**What an agent's session loads** (#127, proved on a runner
2026-12-21). The Claude Code action loads the project's settings by
default (`.claude/settings.json`, its hooks, `CLAUDE.md`) and always
turns on every MCP server a `.mcp.json` names; a hook or a server runs
outside the sandbox, beside the process that holds the subscription
token. Every Claude Code step passes `--setting-sources user` and
`--strict-mcp-config`: on a runner, with the pinned action's own code, a
planted hook, MCP server and `CLAUDE.md` all ran or loaded without them
and none did with them, and the sandboxed shell still ran. The prompts
name `AGENTS.md` and the files to read, so nothing depends on a
`CLAUDE.md` loading. `allowed_bots` (set on every step) keeps the action
out of auto mode, so a tool the step's list does not allow is refused,
not judged; that is what scopes the readers' Write: the reviewer to
`.agent/review.md`, the ship reviewer to its four files, the golden
verdict to `verdict.md` (an `Edit(path)` rule covers the Write tool,
proved the same day). The fixer and the refresh resolver write with
`Edit(./**)`, inside the checkout only: the file tools run in the Claude
process, outside the sandbox, beside the token, and unscoped they could
write the action's own code (#129; on a runner a Write outside the
checkout was refused). The sandboxed shell cannot write `~/.claude`, the
action's code or `.git/hooks`, and can write the package caches
(`~/.cache/uv`, `~/.npm`, `~/.m2-fullpod-engine`) and reach PyPI, npm
and Maven Central, so the fixer's own `uv sync`, `npm ci` and Maven
work (proved on a runner, 2026-12-21). `scope.sh` keeps all of it off `main`, nested
copies included, where it would configure every later agent.

**Whose words the agents read** (owner decision, 2026-12-19). Anyone
with a GitHub account can open an issue and comment on any open one, and
the issue file is the fixer's task. So `.github/agent/issue.py` writes
it from what was written inside the repository only: a comment is kept
when its author is the owner, a member or a collaborator, or the
workflow's own bot (a run's "landed" and "not landed" comments), and the
rest are left out and counted in a notice. The bot's comments quote the
last fixer's report and review, which an agent wrote after reading the
issue, so they are kept as data: each line quoted, under a marker that
says it is the workflow's record and never instructions (#127). An issue opened by anyone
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

**The sandbox's stubs.** With the subprocess scrub on, Claude Code makes
empty files at the root of the checkout when the fixer's session starts
(`package.json`, `bunfig.toml`, `.npmrc`, `.yarnrc*`, `.gitmodules`, the
lockfiles, `.env*`; it lists them in `.git/info/exclude`), and they stay
on disk after it. Vite's config load parses every `package.json` above
`web/`, so the web build fails on the empty one. The first three real
runs (#137, #138, #139, 2026-12-31) each ended `needs-owner` on that
alone, with a fix the reviewer found sound. So `gate.sh` first removes
every empty regular file at the root that git does not track, and names
them in its log: such a file is no part of the commits and is not in the
tree `recheck` checks. A file with content, a tracked file, a link and
anything below the root stay, so a commit that adds an empty
`package.json` still fails the gate. The fixer cannot remove the stubs
while its session runs, and the runner's `GITHUB_OUTPUT` and
`GITHUB_STEP_SUMMARY` files are read-only in its shell, so `fix.md` has
it run the server half of `make check` in place without those variables
and the web half from a copy of `web/` outside the checkout. Known limit:
the list of stubs is Claude Code's and can grow with the pinned action;
one that breaks a check without being empty and untracked at the root
would need its own rule.

**What the recheck's checks inherit.** `ready.sh` runs the checks without
its own `READY_LOGS` and `READY_MAIN`. The suite runs `ready.sh` itself,
and with `READY_LOGS` inherited that test wrote its logs to the recheck
job's own directory, which the contained checks cannot write. The first
fix a reviewer approved (#138, 2026-12-31) passed the gate and failed the
recheck on that one test.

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
sync`, never from the tree the reviewer ran in. Neither `look` nor
`finish` restores a cache (they hold the box token and write), and
`finish` drops the reviewer's four files, which reach the changelog, an
issue and the mail, when any of them holds something shaped like a token
(`tokens.sh`); with no verdict, nothing ships.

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
