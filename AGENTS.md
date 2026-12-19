# Full Pod — working notes for agents and people

Product: rules-enforced Commander vs LLM opponents in the browser.
Full plan (keep in sync): https://claude.ai/code/artifact/80fb3065-6b99-4c96-8e01-95875e118beb
Design records for what is built: `docs/README.md`. Open work: one GitHub
issue per task (rules below). Nothing here restates what `docs/` records.

## Decisions in force

- **No prod deploy yet** (owner decision, 2026-09-15): many days of testing
  on `fullpod-dev` first. B1–B6 in `docs/roadmap.md` stay parked; nothing
  in the backlog should assume a public host.
- **Model policy** (owner decision, 2026-09-14): Haiku-only pilots until the
  whole experience works end to end. Opponent quality/stronger models are
  explicitly NOT the current goal — don't spend effort or money on
  Sonnet/Opus pods, play-strength tuning, or benchmarking until the product
  loop (import → play → log → undo) feels good. Exception (owner decision,
  2026-09-15): one-time, cached generation is where quality is cheap — AI
  deck drafting uses Opus (`FULLPOD_DRAFT_MODEL`), gameplans use Sonnet
  (`FULLPOD_GAMEPLAN_MODEL`). "Haiku shouldn't build decks."
- **Deck generation is not a player-facing feature** (owner decision,
  2026-09-16): decks reach a game only via the registry; `deck_gen` is a
  local authoring CLI whose output is reviewed and committed
  (`docs/golden-decks.md`).
- **Triage is a separate consumer of the report queue** (owner decision,
  2026-09-16): the app never triages, diagnoses, branches or deploys;
  the seam is the queue API (`docs/app-health.md`).
- **Server maintenance and hygiene are CLI tools, not improvised API
  calls** (owner decision, 2026-09-18). Anything an agent or the owner
  does to a running box more than once — working the report queue,
  syncing decks, checking what is deployed — is a subcommand of
  `fullpod_server.client` (or a sibling script) with fixed input, fixed
  output and any message text as a template in the script, tested like
  code; a skill may describe *when* to run it, never compose the calls
  itself. Hand-rolled `curl` against `fullpod-dev` is for finding out
  what the tool should be; it never becomes the process. First instance:
  `client.py reports …` (`docs/app-health.md` "Working it").
- **Nothing vendor-specific in the repo's agent setup** (owner decision,
  2026-09-18): `AGENTS.md` is the instructions (`CLAUDE.md` is one line
  importing it); skills live in `.agents/skills/<name>/SKILL.md` in the
  open Agent Skills format (agentskills.io — `name` and `description`
  frontmatter only, no client-specific fields); `.claude/skills` is a
  symlink to `.agents/skills` because Claude Code does not scan the
  shared path yet, and goes away when it does. "What's next?" is the
  `next` skill: `gh issue list` plus `reports list` on every box.
- **Open work is GitHub issues** (owner decision, 2026-09-29): the daily
  triage run's only way to record a verdict used to be a file in this
  repo, so every report it took became a branch and a pull request the
  owner had to notice and merge — three came and went unseen
  (`docs/app-health.md` "Being told"). An issue is the same paragraph
  with no commit, no branch and no merge, and it keeps what one file per
  task was for: two agents never collide on the backlog. This reverses
  the 2026-09-17 decision that declined issues (`docs/multi-agent.md`,
  which records why it changed); `gh` was already how this repo talks to
  GitHub, and the repository is private, so a player's words filed as an
  issue stay as private as the report they came from.

- **Agents work the issues the triage files** (owner decision,
  2026-12-04; replaces "the triage run fixes server-lane issues itself"
  of 2026-09-30, which its prompt never carried out): the triage labels
  every issue it files `agent`, and `.github/workflows/agent.yml` takes
  it from there. A fixer agent (Opus) works on a branch, the workflow
  runs its own checks, and a reviewer agent (Fable) approves or asks for
  changes. An approved fix lands on `main` with `Closes #N`; an engine
  fix also pushes a fork commit and a `pin/<date>` tag and bumps the pin,
  re-recording goldens only where the fix intends it. Server/web issues
  run in parallel, engine issues one at a time. Two rounds at most, then
  `needs-owner` and the branch `agent/issue-N`. The agents run on the
  owner's subscription and hold no push credential. The owner hands any
  other issue over by labelling it `agent`. See `docs/multi-agent.md`
  "The agent workflow".

- **`main` ships itself after a risk review, and the owner gets one
  email, only when needed** (owner decision, 2026-12-04; amends the
  2026-10-01 decision below): every two hours `.github/workflows/ship.yml`
  checks what `main` has that the box lacks. When CI is green and nothing
  is mid-run, a reviewer agent (Fable) judges the batch and either
  promotes it the way the `promote` skill does or holds it. It holds
  changes to the deploy, stored data, sign-in, money or secrets, an XMage
  release refresh, and anything too large to place a regression in. A
  hold, a `needs-owner` issue, a failed deploy or a red `main` becomes one
  email through the box, sent only when something new needs the owner. See
  `docs/multi-agent.md` "Shipping, and the one email".

- **An agent promotes when the owner says "promote"** (owner decision,
  2026-10-01; reverses "the owner pushes `deploy/dev`"; since 2026-12-04
  `ship.yml` promotes routine batches on its own, above, and the word is
  how the owner ships what it held, or ships sooner): the word
  itself, in the owner's own message for that task — "ship to dev",
  "deploy" or a question about the changelog gets the drafted entry and
  no push. On the word, the agent runs the `promote` skill end to end:
  drafts the changelog entry, commits it to `main` itself, says in one
  message what is about to ship and that it is pushing now, then pushes
  `main:deploy/dev` and watches the deploy. The word covers that one
  promotion, never the next.

- **A paid plan is a Patreon pledge, and it never buys the game** (owner
  decision, 2026-10-03): free / supporter / pro differ only in the ad slot
  and the monthly credit LLM features draw on; every plan plays unlimited
  games against XMage's AI. Accounts link Patreon and the pledge's amount is
  the plan (`docs/plans.md`, `docs/patreon.md`). No ad network and no
  checkout are connected — both wait for a public host.

- **Prod is provider-neutral, and Postgres comes first** (owner decision,
  2026-10-04): the product depends only on containers, Postgres, an
  S3-compatible bucket and a private network — routing, placement and
  draining are our code over Postgres, never a provider feature (no
  `fly-replay`). Fly is today's host, GCP the preferred destination if
  costs allow. More than one machine is a stateless front tier proxying
  to game hosts (JVM + game driver), not web servers beside remote JVMs.
  The order and what is left are in `docs/production.md` ("Remaining
  work"); prod is deferred and there is no umbrella issue (owner decision,
  2026-10-23).
  Decided since (2026-10-05): `fullpod-dev`'s Postgres is Neon (not Fly
  Managed Postgres: $38/month for a 0.8 MB store), the bucket is Tigris,
  and the S3 client is `boto3` (`docs/production.md` decisions 2–4).

## Open work: GitHub issues

- **One issue is one thing you would hand to one agent.** The title is
  the one-liner ("what changes, and why" in one sentence); the body is
  the task. `gh issue list` is the index — there is no index file, and
  an index would be the one thing every change touches again.
- **The owner assigns work** (in the prompt, or by labelling an issue
  `agent` for the agent workflow), so there is no claim field and the
  assignee stays empty. Work only the issue you were given, and leave an
  `agent` issue to its run unless the owner hands it to you.
- **Done means the issue is closed by the finishing commit**: `Closes
  #N` in the message, which GitHub acts on when the commit reaches
  `main`. Anything worth keeping becomes a `docs/` record (present tense:
  how it works, the decisions behind it, known limits); there is no DONE
  section anywhere.
- **A report is named by its id, never by who filed it** (owner
  decision, 2026-12-19): an issue born from a report quotes the report id
  and the reporter's words and calls them "the reporter" (or their seat,
  "You"). Their name, handle and email are private data of the box the
  report came from, where `reports show <id>` has them; none of it goes
  in an issue, a comment, a commit message or `docs/`.
- **Proposals and investigations are issues too**: a new idea is a new
  issue, filed like any other, never an edit to someone else's.
- **Splitting is cheap**: when part of an issue is handed out, cut that
  part into its own issue and link it.
- **The labels are the whole vocabulary**: `feedback` (born from a
  problem report on a box; the body quotes the report id and the
  reporter's words, never who they are), `triage` (filed by the daily triage run and not yet
  read by the owner, who drops the label when they read it), the
  report's own category (`rules` `ui` `opponent` `stuck` `idea`),
  `engine` (the serial lane), `agent` (the agent workflow works it) and
  `needs-owner` (the agent workflow could not land it; removing the label
  puts it back in the queue). A new label is a decision, not a habit.

## Working in parallel (owner decision, 2026-09-17; `docs/multi-agent.md`)

- Always work in your own git worktree (`git worktree add`, or your
  tool's worktree mode); the main checkout is the owner's tree — never
  edit or commit in it.
- Land your own work on `main`: `git fetch`, rebase onto `origin/main`,
  `make check`, fast-forward push. `deploy/dev` is pushed by `ship.yml`
  after its risk review, or by an agent on the owner's word "promote"
  (above).
- Engine changes are one at a time and take their own `engine/mage` clone.

## Non-negotiable design rules

- The engine (XMage) owns all rules and legality. The LLM only chooses among
  engine-enumerated legal options — never executes mechanics. Invalid LLM
  output: reprompt once with the legal list, then safe default (pass priority /
  no blocks). Invalid-action rate is a tracked metric.
- Everything user-visible hangs off the append-only event stream: game log,
  animations, undo, replays. Don't build features against mutable board state.
- Cost discipline is not a retrofit: heuristic auto-pass of trivial priority,
  model tiering (small model for routine choices, frontier for combat/targeting/
  stack), prompt caching (gameplan + rules in the stable prefix).
- AI decks live in a registry: decklist + generated gameplan, cached by
  decklist hash, versioned. Precons first.
- Legal bright lines (plan §07): gameplay and card data free, no bundled card
  images (Scryfall image_uris at runtime; text-only fallback mode must keep
  working), no WotC marks/frames/set symbols, no "MTG"/"Magic" in branding.

## Repo conventions

- `engine/mage` is a checkout (gitignored) of OUR FORK github.com/narfman0/mage
  (a plain fork of magefree/mage), branch `fullpod` = an upstream XMage
  release tag + our engine commits + `Mage.Player.Seat` (the engine as a
  local service; `docs/engine-fork.md`, `docs/rearch.md`). Pinned by
  `engine/mage.pin`; every pin is also a tag `pin/<date>` on the fork. Every
  change under `engine/mage` must be a commit on `fullpod`, pushed
  (`git -C engine/mage push origin fullpod`), tagged, with the new HEAD in
  `engine/mage.pin` and committed here — an unpushed edit is lost on the next
  fresh clone. No product code inside it. Refresh = rebase onto the next
  upstream tag: `docs/engine-refresh.md`. Build it into its own Maven repo
  (`~/.m2-fullpod-engine`, `FULLPOD_SEAT_M2`; `make engine` does).
- Java: system JDK 25 (`java-25-openjdk-devel`) works — the project compiles
  with `--release 21`. Maven is project-local at `tools/maven/bin` (installed
  by `make engine`; add to PATH for manual mvn). Build the engine with
  `make engine` (idempotent clone + build); run its harness with
  `cd engine/mage && mvn -Dmaven.repo.local=$HOME/.m2-fullpod-engine/repository test -pl Mage.Player.Seat`.
- Free smoke test, no API keys: `make server` with `FULLPOD_OWNER_EMAIL` set,
  then "Quick game" (you vs XMage's AI). Env rules: `docs/configuration.md`.
- Commit messages say what changed and why, in the same voice as `docs/`;
  a task's finishing commit closes its issue (`Closes #N`).
