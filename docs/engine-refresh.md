# Refreshing the engine: rebase the fork onto the next XMage release

The fork (`engine-fork.md`) is upstream's release tag plus a short series of
commits. Moving to a newer XMage is a rebase, not a re-vendor — and in the
good case nobody does it: two workflows carry a release from upstream to a
merged pin on `main`.

## The automated path (as built, 2026-09-17; rehearsal, resolver and verdict 2026-09-24)

Four paths, two workflows. What every one has in common: nothing lands
on `fullpod` or on `main` that the seat harness and the golden games have
not passed on that exact commit.

**Stage one — `engine-upstream.yml`** (daily at 06:17 UTC since
2026-12-20, Mondays before; or Run workflow with a
tag). Finds upstream's newest stable release (`gh release list
--exclude-pre-releases`; betas are pre-releases, `master` is daily card
churn), and the release the fork's `fullpod` sits on (`git describe --match
'xmage_*'` — the fork carries upstream's release tags, so no state file
records the base). Same tag: done. Otherwise the `refresh` job rebases
`fullpod` onto the new tag in a clone of the public fork, builds the seat
modules and runs the harness, and hands the branch on as a git bundle;
the `refresh-push` job pushes it (`--force-with-lease`, so a push that
landed since the clone is never overwritten), pushes the release tag and
a `pre-refresh/<tag>` tag at the old head, and dispatches stage two.

**Who holds what** (#124). The job that builds and runs upstream's code
holds nothing that writes: a read-only repository token, in the one step
that asks GitHub for the release, and no secret; a clone without
credentials; no cache (below). The job that pushes builds
nothing and takes nothing on that job's word: in a fresh clone, with git
hooks off, it does the rebase again (`.github/engine/take-refresh.sh`)
and takes from the bundle at most one commit on top, the re-recorded
fixture (below), and only when the rest of the bundle's tree is the one
its own rebase made. A release tag is upstream's to choose: it reaches
the shell through `env:`, never `${{ }}` in a script, and only in the
shape `xmage_[0-9A-Za-z._-]+` (a commit id, for a rehearsal's target);
anything else stops the run.

**The rehearsal** (Run workflow with `rehearse`; 2026-09-24; by hand
only since 2026-12-20, below).
Upstream releases every month or two and the fork carries ~70 commits,
68 files of them in core, so the release-day rebase would be the first
time anyone learned which of them fight. The rehearsal is the same
rebase onto upstream `master`'s newest commit whose own build passed
(`maven.yml`'s `build` check; a broken day on master is not our
conflict), pushed to `refresh/master-<date>` on the fork — `fullpod` is
never touched — and handed to stage two with `land` off, so the harness
and the goldens run on it too. Green means the next release will rebase
clean and build; a conflict is found weeks before the release exists,
and goes to the resolver like a real one. `tag` names any commit or tag
in either mode.

**What the resolver costs, and when it runs** (owner decision,
2026-12-20). The resolver bills `ANTHROPIC_API_KEY` (kept over the
subscription token so nothing here needs renewing every year), about
$6–8 a run. Until 2026-12-20 the rehearsal ran every Thursday and
master conflicted nearly every week, so most of that spend went on
branches nothing landed; and every Monday of November paid again for
the same release because the run's push kept failing. Now the rehearsal
runs only by hand, before a release worth worrying about, and a
scheduled run pays for a release once: the `once` job tags the fork
`resolver-tried/<name>` before the agent's first attempt, and a
scheduled run that finds the tag stops there and says so in its
summary. Run workflow by hand to resolve it again. With that guard the
release check runs daily (owner decision, 2026-12-20), so a release
starts its way to a pin the morning after it is published rather than
up to six days later: the look costs a minute of Actions time and no
agent when the fork is already on the newest release, and a release
that conflicts pays for one resolver attempt however many days it
stays unlanded.

**The resolver** (the `resolve` job; 2026-09-24). A conflict, in a
release or a rehearsal, still fails the `refresh` job with the stopping
commit and the conflicting files in the summary and pushes nothing;
the `resolve` job then runs the Claude Code GitHub Action
(`anthropics/claude-code-action`, model `RESOLVER_MODEL` at the top of
the workflow) on a credential-free clone of the fork. It redoes the
rebase on `refresh/<name>`, resolves each conflict from the fork commit's
own message and `engine-fork.md` — one commit per fix, a commit upstream
now carries dropped and named — builds and runs the seat harness, and
writes `resolution.md`: one section per conflict, the dropped commits,
the harness reading. It cannot push (the clone's remote is the plain
URL; the checkout keeps no token), holds no secret but the API key, and
is handed the job's read-only repository token rather than the Claude
app's write token; its job can write nothing (`multi-agent.md` "What the
agents can touch"). Its tools are the git subcommands a rebase needs,
Maven, and reading and editing files; its shell runs in Claude Code's
sandbox. The steps after it check the clone is at a finished
rebase with a clean tree on top of the target, run the harness once more
and bundle the branch. A job of its own, `resolve-push`, takes the
bundle into a fresh clone with git hooks off and checks it there
(`.github/engine/check-resolved.sh`): the branch sits on the target,
adds no more commits than the fork carries (plus the fixture), and
changes no file that no fork commit changes, never the fork's own
`.github/` (whose workflows run with the fork's secrets, and the fork
token has Workflows write), even where one of ours does (#131), and no
symlink or submodule. Then it pushes `refresh/<name>`
with the fork token, dispatches stage two with `land` off, and opens a PR on the
fork (`refresh/<name>` → `fullpod`) whose body is the resolution and the
harness result. The resolution reaches the PR and the summary only when
it holds nothing shaped like a token (`.github/agent/tokens.sh`). The run still fails — GitHub mails a failed run to the
owner — and the mail now points at a PR with the reading done. Landing
it is the owner's, and it is never the merge button: the branch is
`fullpod` rewritten on top of the target, so its commits are the twins
of `fullpod`'s own and any merge pits each against itself. It lands the
way stage one lands a release — tag the old head `pre-refresh/<name>`,
push the branch over `fullpod` with `--force-with-lease` (the PR body
carries the two commands), then Run workflow on stage two for the new
head. GitHub then shows the PR as merged. An unresolvable conflict is a good result too: the agent
aborts, writes which commit, which file and what the two sides want,
and the run fails with that in its summary and nothing pushed.

**Stage two — `engine-pin.yml`** (dispatched by stage one; Run workflow
with a sha, or with nothing for the head of `fullpod`, for any other
engine bump; `land` off = build and test only, nothing pushed, and then
any commit of the fork is accepted, not only one on `fullpod`). The only
CI that builds the engine. The `build` job runs `engine/setup-engine.sh`
at that sha (the script a dev box runs), the seat harness and `make
goldens`, and holds nothing that writes: a read-only token in no step's
environment, a checkout without credentials, no secret, and no cache
(its outcomes decide the merge). The `land` job then works from a fresh
checkout of `main` and a fresh bare clone of the fork in which nothing
was built, with git hooks off: a one-file commit bumping
`engine/mage.pin` on `engine-pin/<pin>`, a PR, and — when harness and
goldens both passed — the `pin/<date>` tag pushed to the fork and the PR
rebase-merged. The workflow grants no permission at the top; each job
names its own. The `sha` and `upstream` inputs reach the shell through
`env:` and are checked for their shape first. The same `ci.yml` checks run
first in the workflow, since a branch pushed with the repository token
gets no PR checks of its own. When something failed, the PR stays open
saying what, no tag is pushed, and the run fails: a golden that no longer
replays is the review step, not a nuisance — an upstream rules or card
change is exactly what the goldens exist to catch.

**The verdict** (the `verdict` job; 2026-09-24). When the goldens failed,
the action (model `VERDICT_MODEL`) reads the pytest output (`golden-report`
artifact), the surefire reports, the goldens' own `golden.json` files
and the fork commits between the current pin and the build, and writes
one reading per failed golden: an upstream rules or card change the
golden should now record (which upstream commit, which card or rule), a
regression in one of ours (which commit, which hunk), or unclear and
what would settle it — then one line of advice (re-record which, or fix
what). It changes nothing and posts nothing itself: its job's token
only reads, and the action is handed that token rather than the Claude
app's. The workflow puts the reading in the run summary and, from a job
of its own (`verdict-post`), as a comment on the pin PR when one exists
(it runs when `land` failed, which is when the PR stays open). Neither
place is masked the way a log is, so a reading that holds anything
shaped like a token is not posted (`tokens.sh`, checked again from a
fresh checkout before the comment). The agent reads and runs only `git
log`, `git show` and `gh api` on the two repositories' commits, and its
shell runs in Claude Code's sandbox (`multi-agent.md` "What the agents
can touch"). The agent's transcript never leaves the runner. Re-recording a golden stays a reviewed change (`engine.md`
"Golden games").

The harness holds one serialized game,
`SnapshotResumeTest`'s board saved by another process (`save-resume.md`
"Snapshots"). A refresh that reshapes any class it names fails that test
with the re-record command in the message; re-recording it is part of the
refresh, not a regression, and the refresh workflow does it
(`.github/engine/harness.py`, since 2026-12-19; three rehearsals in a row
had gone red on nothing else). Both paths run the harness through that
script before they push: the clean rebase in the `refresh` job, which
builds the seat modules for it, and the resolver's result in `resolve`.
When every failure is that test saying "the fixture no longer reads", the
script runs the test's own record command, commits the fixture file alone
on top of the rebased branch ("Seat: the foreign snapshot re-recorded on
<target> (<class> changed shape)"), and runs the harness again; the
second result is the one reported, so a resume that breaks on the new
file is still red. It does not re-record when anything else failed too,
or commit when the record run fails or leaves the file unchanged. The
run summary and the resolver's PR say when it happened and which class
forced it. By hand the command is the one in the test's message.

Two seams the resolver path leaves to whoever lands it (seen on the
1.4.62 refresh, 2026-10-05): stage one is what pushes upstream's release
tag to the fork, so a branch landed from a resolver PR needs the tag
pushed by hand (`git push origin refs/tags/<tag>`) before stage two can
name the branch's commits; and this repository does not let Actions open
pull requests, so stage two pushes `engine-pin/<pin>` and the fork's
`pin/<pin>` tag and then fails at `gh pr create` — the pin commit is
landed by rebasing that branch onto `main` and fast-forwarding.

A third, the one that shipped broken: our `Mage.Player.Seat/pom.xml` names
XMage's version as its parent, and a release that bumps upstream's version
leaves ours behind. Nothing fails at build time — Maven resolves the old
`org.mage` jars from any cache that holds them, so the harness and the
goldens pass against the *previous* release — and a box, which ships no
such jars, cannot load the engine. The 1.4.62 refresh deployed that way
(#75). `engine/setup-engine.sh` and the `Dockerfile` now refuse a seat
parent that differs from XMage's version; bumping it is part of every
refresh that changes the version. The same refresh changed
`GameImpl.resume()`'s turn notice into a logged line, which broke a resumed
game's seq continuity; the fork tells the table without logging it.

**The 1.4.63V2 refresh (2026-11-26) was done by hand**, from a clone with
the owner's login, because stage one could not finish: upstream changed
files under `.github/workflows`, which `ENGINE_FORK_TOKEN` may not push
(it lacks the Workflows permission), the Actions artifact quota was full,
so the resolver's log upload failed and the push after it was skipped,
and the resolver ran out of turns on its one attempt at V2. The rebase
itself was small: 597 upstream commits under 103 of ours, two stops, both
in `ComputerPlayer.java`, where upstream rewrote the AI's payment code
(the snapshot's `readObject` now rebuilds one transient field, not three;
the own-spell skip sits beside upstream's new still-possible skip). What
the release asked of the seat module is one commit on top: the parent
version, the foreign snapshot re-recorded, and the convoke test, since
1.4.63 makes Convoke one action over several creatures (`board-ui.md`
"Convoke and delve"). No golden changed.

Two checks belong before the pin lands, because the image build runs
them and a pin that fails there fails at deploy: `preprocess coverage
--strict` against the refreshed engine and the card data the deploy will
use (the `fullpod-oracle` image's bulk, not a dev box's older one), and
`precon_sync --check`. On this refresh coverage read 32,438 of 32,831
with none missing, the 160 precons were clean, and the sync added four
the release unlocked (Blame Game, Multiverse Reforged, Revenant Recon,
Wakanda Forever), which landed with their strategy lines and reviewed
gameplans the next day (#96).

**The 1.4.64V1 refresh (2026-12-30) was rebased and gated by hand too**, on the `ai`
host, after stage one stopped on a conflict and its resolver's branch came
back without a `resolution.md`. 319 upstream commits under 112 of ours,
seven stops, each resolved inside its own commit:

- *Aminatou, Veil Piercer* (card and test, both added on both sides).
  Upstream implemented her (`1713c0ed85`, its miracle rework), so the
  card and test are upstream's. What is left of our commit is the set
  line for Winter, Cynical Opportunist, which it also carried, under a
  name that says so.
- *Aminatou: grant miracle in hand only.* Dropped, the one commit this
  refresh drops: upstream's `GainMiracleAbilityAllEffect.apply` reads
  `controller.getHand()` and nothing else.
- *Snapshot resume* (`GameImpl`). Upstream put a second transient
  collection beside the loop check, the queue of triggered mana abilities
  (`4350db84e9`), declared `final`. A game read from a file has null
  there, so it loses its `final` as the loop check did and `readObject`
  rebuilds it.
- *Wheel of Misfortune.* Not dropped, though it was carried to be: the
  maintainers closed the PR for a simpler fix (`e7b40119b2`), and the
  hint stays on top of it (`engine-fork.md` "XMage's CPU: piles and
  numbers", "Upstream").
- *A trigger's target options* (`SimulatedPlayer2`): our constant, in
  upstream's reworked field block.
- *The mana a tap triggers* (`ManaOptions.addManaVariation`): upstream's
  new skip for a source that makes no mana (`7a67a2c429`), then ours.
- *Lands pay after a delve* (`SpecialAction`): our `limitsManaAbilities`
  beside `getManaOptions`, which upstream gave a player id (`c24f0f92cc`).

One commit broke without a stop: `TriggerOptionsMemoryAITest` called
`Target.getTargetOptions` without the controller id upstream now asks for
(`f454bec5e4`). It is fixed in the commit that adds the test. Neither refresh workflow
compiles `Mage.Tests`, nor does the fork's `seat.yml`, so a rebase with no
stop there would have landed it broken.

The resolver's branch differed from this one in two places, and was wrong
in one. It dropped the Wheel commit for upstream's range, a change in what
the CPU does that the fork had not decided. And it kept the new queue
`final`: the first land tapped under a Mana Flare in a resumed game throws
`NullPointerException` in `GameImpl.addTriggeredAbility`. The seat commit's
new test, `SnapshotResumeTest#aResumedGameResolvesATriggeredManaAbility`,
fails that way without the `readObject` line.

The seat commit on top holds the parent version, the foreign snapshot
re-recorded and that test. No prompt changed shape. Gates on
`cfe6d709ea`, from a clean build into a Maven repo with no `org.mage` jar
in it: the harness 147 run, none failed, the recorder skipped; the goldens
29 passed, none changed (one replay of `wardens-remembered` in 52 rendered
the question at seq 196 without its `source.id`, in a full run of the
server tests; it did not happen again, on a loaded host or an idle one,
and its cause is not proven — a three-hex log ref shared by two objects
of one name resolves to neither, by design, and object ids are random in
every run); and in `Mage.Tests` the fork's 28 classes,
`AI/basic`, `cards/mana`, `commander` and upstream's own miracle,
Aminatou and alternate-payment tests, 591 run in 131 classes, none failed,
24 skipped by upstream. The seat module's third-party jars are the same
37. Upstream's root pom now lists Google's Maven Central mirror ahead of
JBoss; its one new dependency (`imageio-webp`) is the client's.

Of the two image-build checks, one stopped the pin for an afternoon.
`preprocess coverage --strict` against the oracle image's bulk of
2026-12-28 read 32,500 of 32,894, 393 off Scryfall and **one missing:
Turbulent Fields**, which upstream listed from a preview (`2a31c60826`) in
Nauctis: The Sunken Realm Commander, a set due 2027-02-05. Scryfall listed
the set with four cards that day and not this one. That is the direction
the check exists for, an engine ahead of the card data, but for a card
nobody can own; the owner decided the same day that the check waits for a
name only a set not yet out implements and names it on every run
(`derived-data.md` "Coverage"). With that the same run reads one waiting
and none missing, and the pin landed.
`precon_sync --check` was clean (164), and a sync adds one deck the
release unlocks, Tricky Terrain (added the same day, with its reviewed
gameplan).

Known limits: no smoke game in stage two (it needs the Scryfall oracle
bulk for the card index; the goldens boot a seat JVM the server's way, and
`deploy-dev.yml` plays the real smoke against the box). `main` never
deploys itself, so a landed pin reaches `fullpod-dev` with the owner's
push to `deploy/dev`, as everything does. The rehearsal rebases onto
`master`, which is what the next release will be cut from, but not the
release itself: a conflict resolved in a rehearsal against master is
re-resolved on release day only if the same hunks moved again; the
resolver PR's branch is the head start either way. Whether the fork
should *land* master weekly rather than releases is an owner decision:
the gate is the same harness and goldens, the cost is goldens changing
more often (a card text, a rules tweak), the gain is conflicts in weekly
doses and upstream's new cards a month sooner.

**Setup, once.** A fine-grained personal access token for `narfman0/mage`
alone (Contents: read and write; Pull requests: read and write, for the
resolver's PR; Workflows: read and write), stored here as the repository
secret `ENGINE_FORK_TOKEN`. The Workflows permission is needed whenever
upstream changes a file under its own `.github/workflows/` after the
release the fork sits on: the rebased branch then carries that change,
and GitHub rejects the push ("refusing to allow a Personal Access Token
to create or update workflow ... without `workflow` scope"). The
rehearsals of 2026-12-10 and 2026-12-17 stopped there; the permission was
added on 2026-12-19.
`ANTHROPIC_API_KEY` as a repository secret for the resolver and the
verdict (a Claude subscription's `claude_code_oauth_token` from
`claude setup-token` works instead; one line in each workflow). Everything
else in this repository — the dispatch, the branch, the PR, the merge —
uses the repository token. Failed-run mail is GitHub's default
notification for the owner (Settings → Notifications → Actions, if it
ever goes quiet). The agents hold no GitHub token that writes: the
checkouts they run in keep no credentials, and the writing tokens are
set only on the steps that push, dispatch, and comment, in jobs where
nothing was built. The resolver and the golden verdict load user
settings only and start no MCP server but the action's
(`--setting-sources user --strict-mcp-config`), so a `.claude/`,
`.mcp.json` or `CLAUDE.md` in upstream's tree configures nothing, and
the verdict may write `verdict.md` alone (`multi-agent.md` "What an
agent's session loads", #127). The resolver writes with `Edit(./**)`,
inside the checkout only: its file tools run outside the sandbox, beside
the API key (#129). The verdict that reaches the pin PR is the exact
file the verdict job gave the digest of (`take.sh`, #129).

**Caches** (#124, #127). Maven runs plugin jars from `~/.m2` unchecked,
a cache is whatever the last job that saved its key left, and any job on
`main` where untrusted code runs before a JavaScript action (an agent's
gate, upstream's build) holds the runtime token that saves one, under any
key it likes. A prefix restore (`restore-keys`) takes whatever matches,
and an exact key can be saved first by whoever guesses it, so a cache is
trusted for nothing. The engine's third-party jars are read and written
by one job, `browser-checks.yml`, which builds `main`'s own pin with no
secret, by that exact key and never by prefix, and whose result is a
badge. No other job restores them: the pin `build` and the refresh
(whose outcomes decide a merge and the fixture pushed to the fork), the
resolver (which holds the API key), the agent's fix job (which holds the
subscription) all fetch every jar from Maven Central, a few minutes
more. No job where an agent or an unread build runs saves a cache, and a
job that holds a secret, writes, or decides what lands restores none.
`test_workflows.py` holds all of it.

**Upstream's code next to a secret** (#129). A refresh that rebases
cleanly lands upstream's release on `fullpod` and the pin with no person
reading it, as the owner decided; what runs that code is contained
instead. The agent's fix job builds the engine at `main`'s pin before
its fixer, which holds the subscription token, starts: the build runs
through `.github/agent/contain.sh` (its own PID namespace, the
filesystem read-only but the build's own directories, the clone's `.git`
read-only, no Docker socket, no `sudo`), so nothing it starts is alive
when the token arrives and nothing it writes is a setting the action
reads (`multi-agent.md` "What the agents can touch"). The same holds
where upstream's code runs before an upload (#131): the pin `build`
job's engine build, harness and goldens, the refresh's build, harness
and bundling, and the resolver job's git and harness in the fork's clone
after the agent all run through `contain.sh --tree`, so nothing they
start outlives them to read the upload action's `ACTIONS_RUNTIME_TOKEN`
and make an artifact of the run; and the jobs that take those artifacts
with a secret (`refresh-push`, `resolve-push` with the fork token, the
verdict with the API key, `verdict-post`) take each by its exact name
through `.github/agent/artifact.py`, which writes no entry outside its
directory (`multi-agent.md` "Artifacts"). The harness's one output, the
class that changed shape, comes out of the contained step through a file
of its own and only in a class name's shape. The resolver's agent and
the verdict start with `~/.claude` removed and may not pass `--output`
to git. Those jobs also give up root before upstream's code or the
agent runs (`sandbox.sh`: no `sudo`, no setuid program, no Docker), so
nothing can read the runner's memory, where the API key is kept. Their
git runs no fsmonitor or hook, `contain.sh --tree` keeps the workspace's
own `.git` read-only, and the last step removes that `.git`, so
`actions/checkout`'s post step runs nothing they planted there. Their
uploads wait for `no-links.sh`, because an upload follows a link
(#133; `multi-agent.md` "Root, the checkout's post step, and links").
The monthly cold build, which holds the Fly token, builds `deploy/dev`,
never `main` (`deploy-fly.md` §11); so does the weekly oracle image
every deploy builds from (`derived-data.md`). It and `deploy-dev.yml`
install flyctl at a fixed version, never "latest"; raise it by hand.

**Working on the engine while a refresh lands.** Stage one rewrites
`fullpod` (rebase); a clone with unpushed engine commits rebases onto the
new head (`git rebase origin/fullpod`). The old head is `pre-refresh/<tag>`
and every pin is a `pin/*` tag, so nothing is lost. Engine changes stay one
at a time (`AGENTS.md`); 06:17 UTC, when the daily check runs, is the slot
to avoid. A `refresh/*` branch is a proposal: it is never built into a
box, and a resolver PR left unmerged is overwritten by the next run of
the same name.

## By hand

What the workflows do, for a conflict the resolver could not finish or a
box with no Actions:

1. **Pick the tag.** Upstream tags every release (`xmage_1.4.62V1` is
   current; `master` gets daily card churn — pin tags, not `master`).
2. **Tag the current pin** so old product commits still build after the
   force-push: `git -C engine/mage tag pin/<date>` (already the convention:
   every bump is a `pin/<date>` tag).
3. **Rebase.** `git -C engine/mage fetch upstream --tags` then
   `git rebase --onto <new tag> xmage_1.4.62V1 fullpod`. Only the
   engine commits can conflict (the module directory is ours alone);
   resolve, keep them one commit each.
4. **Build and test.** `engine/setup-engine.sh` builds; `mvn test -pl
   Mage.Player.Seat` (against `FULLPOD_SEAT_M2`) runs the harness; the
   classpath cache in `~/.fullpod/classpath/seat-<pin>.deps.txt` is keyed by
   pin, and the card DB is rebuilt by `prewarm` (`--scan-only`).
5. **Push and pin.** `git push -f origin fullpod`, tag the new head
   `pin/<date>` and push the tag, write the sha to `engine/mage.pin`, run
   `make check`, `make goldens` and `make smoke`, commit. CI checks the pin
   is a commit of the fork's `fullpod` before a deploy. (Or, after the
   push: Run workflow on `engine-pin.yml`, which is steps 4–5.)
6. **Data.** `make data FORCE=--force` regenerates the implemented-card list
   from the new `Mage.Sets` sources (the image derives it at build time).
