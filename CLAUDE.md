# Full Pod — working notes for Claude

Product: rules-enforced Commander vs LLM opponents in the browser.
Full plan (keep in sync): https://claude.ai/code/artifact/80fb3065-6b99-4c96-8e01-95875e118beb
Design records for what is built: `docs/README.md`. Open work only: `TODO.md`
(a finished TODO becomes a docs/ record, not a DONE section).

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

- `engine/mage-bench` is a checkout (gitignored) of OUR FORK
  github.com/narfman0/mage-bench, branch `fullpod`, pinned by
  `engine/mage-bench.pin`. Upstream is GregorStocks/mage-bench. Every change
  under `engine/mage-bench` must be a commit on `fullpod` (one per fix,
  PR-shaped), pushed to the fork (`git push fork fullpod`), with the new HEAD
  written to `engine/mage-bench.pin` and committed here — an unpushed edit is
  lost on the next fresh clone. Don't accumulate product code inside it.
  Engine refresh recipe: `docs/engine-refresh.md`.
- `engine/mage` is a checkout (gitignored) of the NEW engine fork
  github.com/narfman0/mage, branch `fullpod` = upstream XMage release tag +
  our engine commits + `Mage.Player.Seat` (`docs/rearch.md` §7–9). Build it
  against its own local repo so it never clobbers the mage-bench build the
  product still runs on (same `org.mage:*:1.4.61` coordinates):
  `mvn -Dmaven.repo.local=$HOME/.m2-fullpod-engine/repository ...`. Pins are
  tags (`pin/<date>`); refresh is a rebase onto the next upstream tag.
- Java: system JDK 25 (`java-25-openjdk-devel`) works — the project compiles
  with `--release 21`. Maven is project-local at `tools/maven/bin` (installed
  by `make engine`; add to PATH for manual mvn). Build the engine:
  `cd engine/mage-bench && PATH="$PWD/../../tools/maven/bin:$HOME/.local/bin:$PATH" make build`
  or just `make engine` from the root (idempotent clone+patch+build).
- Free smoke test, no API keys: `make server` with `FULLPOD_OWNER_EMAIL` set,
  then "Free practice" (you vs XMage's AI). Env rules: `docs/configuration.md`.
