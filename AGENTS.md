# Full Pod — working notes for agents and people

Product: rules-enforced Commander vs LLM opponents in the browser.
Full plan (keep in sync): https://claude.ai/code/artifact/80fb3065-6b99-4c96-8e01-95875e118beb
Design records for what is built: `docs/README.md`. Open work: one file per
task in `todo/` (rules below). Nothing here restates what `docs/` records.

## Decisions in force

- **No prod deploy yet** (owner decision, 2026-09-15): many days of testing
  on `fullpod-dev` first. B1–B6 in `docs/roadmap.md` stay parked; nothing
  in `todo/` should assume a public host.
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
  (`todo/golden-decks-authoring-pipeline.md`).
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
  `next` skill: `head -1 todo/*.md` plus `reports list` on every box.

## Open work: the `todo/` directory

- **One file is one thing you would hand to one agent.** Kebab-case slug,
  no numbers, no dates in the name; the first line is a `#` one-liner, so
  `head -1 todo/*.md` is the overview. There is no index file — the
  listing is the index, and an index would be the one file every change
  touches again.
- **The owner assigns work** (in the prompt), so there is no claim field.
  Work only the file you were given.
- **Done means the file is gone**, deleted in the same commit as the
  change. Anything worth keeping becomes a `docs/` record (present tense:
  how it works, the decisions behind it, known limits); there is no DONE
  section anywhere.
- **Proposals and investigations are files too**: a new idea is a new
  file, written and landed like any other change, never an edit to
  someone else's task.
- **Splitting is cheap**: when part of a file is handed out, cut that part
  into its own file first.

## Working in parallel (owner decision, 2026-09-17; `docs/multi-agent.md`)

- Always work in your own git worktree (`git worktree add`, or your
  tool's worktree mode); the main checkout is the owner's tree — never
  edit or commit in it.
- Land your own work on `main`: `git fetch`, rebase onto `origin/main`,
  `make check`, fast-forward push. Never push to `deploy/dev` (owner-only).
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
  then "Free practice" (you vs XMage's AI). Env rules: `docs/configuration.md`.
- Commit messages say what changed and why, in the same voice as `docs/`;
  a task's finishing commit deletes its `todo/` file.
