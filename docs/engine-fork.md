# Engine: the mage-bench fork — design (as built, 2026-09-15)

`engine/mage-bench` is a gitignored checkout of our fork
github.com/narfman0/mage-bench, branch `fullpod`, pinned by
`engine/mage-bench.pin`. Upstream is GregorStocks/mage-bench. Refresh
recipe: `engine-refresh.md`. Conventions (also in `CLAUDE.md`): every
change is one PR-shaped commit on `fullpod`, pushed to the fork, with the
new HEAD written to the pin and committed here; no product code lives in
the fork.

## Why a fork, not a patch file

The former single patch file became the reviewable commits below, plus
"engine: refresh vendored XMage to 1.4.61V1". Upstream PRs can be opened
per commit; a refresh is a rebase rather than a re-diff. Fresh clones are
reproducible from the pin.

## Our commits on `fullpod`

- Pilot cache-stable context (chunked context window, true-tail cache
  breakpoint) and the native Anthropic client — the basis of the 88% cache
  hit rate. Includes the `cache_control`-on-`tool_result` fix.
- Warm-bridge attach (`connect_bridge_http`, keepAlive `join_table`).
- Deck-line name fallback: XMage resolves `[SET:NUM]` strictly; Scryfall's
  newest printing is often absent, so each deck line falls back to
  `CardRepository` by name.
- Mana-colour auto-pick (`ManaColorChooser` + a GAME_CHOOSE_CHOICE handler
  at the decision boundary; JUnit tests).
- `rollback_turns` MCP tool + auto-grant of rollback permission (undo).
- Card types on battlefield permanents and hand cards (`types`, the
  engine's current `CardType` names) — the board lays itself out in rows.
- State log (`-Dxmage.bridge.stateLog`): every distinct projected game
  state as a JSONL line, plus `moves` (zone/controller changes since the
  previous line, diffed at the source; a spell and the permanent it becomes
  have different stable ids, so same-name leave+arrive pairs into one move).
  The host tails it for continuous boards and motion. Off by default.
- Golden fixtures regenerated for `types`/`uid`; `buildStateSignature`
  skips `uid` and golden normalisation pins it. **Rule:** any bridge change
  that alters the published state (new fields on cards/players/stack)
  needs `make regen-golden` in the fork — run it *sequentially*; four
  engines in parallel ran the 32 GB dev box out of memory — and a re-run
  of a few `-m golden` tests to prove the fixtures are stable across runs.
  Anything derived from a UUID is per-run and must stay out of them.
- Triggered-ability naming: `AbilityView` hardcodes its name to the literal
  "Ability" and never sets `displayName`, so every option in a "pick
  triggered ability" prompt arrived identically named and its rule text was
  dropped. `safeDisplayName` now unwraps `AbilityView` to its source card
  (as it already did `StackAbilityView`) and target entries carry the rule
  text as `rules` + `text` under `target_type: "ability"`.
- Resume (`save-resume.md`): `ReplayScript` + `ReplayFeederCollector`
  answer a game's recorded decisions inside the server from a
  `server_game_events.jsonl` (`GameOptions.replayFrom`, set through the
  observer's table command like `gameSeed`); the bridge holds through the
  last recorded seq (`hold_for_replay` MCP tool / `-Dxmage.bridge.
  holdThroughGameSeq`). The hold is handler config that survives
  `join_table`'s fresh handler — the first version set it on the handler
  that join_table then replaced, so the bridges acted during the replay and
  a two-human table diverged on the first real try. Ability choices and
  same-name cards replay by content (rule text / index / name), not by
  short id — abilities have none until they are answered. Headless players
  are seated by config order (`MatchOptions.seatNames`), so a pod's turn
  order is the host's, not the join race — a resumed three-pilot pod used
  to diverge at the mulligans. `tests/test_golden_resume_from_record.py`
  pins it: full game, half game + concede, resume from the half's record
  with both bridges polling, decisions and log identical, an ability
  choice inside the recorded half.
- Two-way `chooseUse` labels: `HumanPlayer` ships `trueText` /
  `falseText` as `UI.left.btn.text` / `UI.right.btn.text` on the GAME_ASK
  message; `ActionResult` carries them as `yes_text` / `no_text` and names
  them in `respond_with`. Tireless Provisioner's Food / Treasure was a
  bare Yes / No before (`board-ui.md`).
- `choice=no` on `GAME_CHOOSE_ABILITY` cancels the activation (a null
  ability, XMage's own back-out); the spell-cancel system message names
  the spell and the cost still owed. Observer keepAlive command
  `{"command":"end_table"}` removes the table it created, ending the game
  on the server (`game-runtime.md` Leaving ends the game).
- `offer_mana_sources` MCP tool: mana-only permanents in GAME_SELECT
  choices (`action: "mana"`, `mana_abilities`) so a human seat can tap a
  source itself before casting; sticky handler config like
  `maxInteractionsPerTurn`, off for pilots. Golden
  `test_golden_crystal_vein_manual_mana.py` (`board-ui.md` "Tap your own
  mana first").
- Cherry-picks, authorship kept — from ouhenio: per-blocker legal
  attackers (`can_block`), per-game RNG seed (`GameOptions.gameSeed`,
  also accepted by the observer's create-table command), observer fixes
  for a second game in one JVM, per-bot AI skill, readiness for all-bot
  tables; from AlexSenko37: mana auto-tap off-colour fix, LLM timeout no
  longer costs a move (retries first), malformed tool args reported to the
  model, and ten harness faults (mana/counters/lands, decision-specific
  error text, choice-by-name, text-only-reply nudge). Deliberately left
  out: draft bot, websites, published games, export-schema changes, RL
  recorders, deterministic tie-break, their human seat, thinking capture.

## XMage version

Vendored XMage is 1.4.61V1: +3 751 cards / 14 sets over the previous
tree; mutate is implemented upstream (Cubwarden loads); Dina's Guidance is
in. Refresh roughly monthly with each XMage release. The classpath cache
is keyed by engine version.

## RNG note

XMage has one static `Random` per JVM. With `gameSeed` a *sequential*
game is reproducible; concurrent games on the shared engine interleave
draws, so the host marks overlapping games non-resumable and refuses a
resume while another game runs. A game-scoped RNG would lift both limits
(`save-resume.md`, phase 7).

## Upstream status

- #1544 engine bump — open, ready.
- #1545 mana chooser and #1546 rollback tool — closed for now; reopen
  rebased once #1544 lands (branches `mana-color-chooser` /
  `rollback-turns` on the fork).
- Consider depending on XMage as a pinned upstream tag + patch series
  instead of a vendored copy.

Verification baseline: 1 318 Python tests, 112 bridge JUnit tests, a live
CPU game with `can_block` populated.
