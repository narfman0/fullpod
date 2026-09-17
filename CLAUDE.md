# Full Pod — working notes for Claude

Product: rules-enforced Commander vs LLM opponents in the browser.
Full plan (keep in sync): https://claude.ai/code/artifact/80fb3065-6b99-4c96-8e01-95875e118beb
Design records for what is built: `docs/README.md`. Open work: one file per
task in `todo/` (rules in `TODO.md`, which holds only the decisions in
force). A finished task is deleted in the same commit as the change and
becomes a docs/ record if worth keeping — never a DONE section.

## Working in parallel (user decision, 2026-09-17; `docs/multi-agent.md`)

- Always work in a git worktree (`claude -w <name>`); the main checkout is
  the owner's tree — never edit or commit in it.
- Work only the `todo/` file you were given; the owner assigns and
  de-conflicts. A new idea or proposal is a new file in `todo/`, not an
  edit to another task.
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
- Model policy (user decision, 2026-09-14): Haiku-only pilots until the whole
  experience works end to end. Opponent quality/stronger models are explicitly
  NOT the current goal — don't spend effort or money on Sonnet/Opus pods, play
  strength tuning, or benchmarking until the product loop (import → play →
  log → undo) feels good. Exception (user decision, 2026-09-15): one-time,
  cached generation is where quality is cheap — AI deck drafting uses Opus
  (`FULLPOD_DRAFT_MODEL`), gameplans use Sonnet (`FULLPOD_GAMEPLAN_MODEL`).
  "Haiku shouldn't build decks."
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
