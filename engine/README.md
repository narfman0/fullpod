# Engine: our mage-bench fork (XMage + bridge + observer + pilot)

Goal: validate the whole thesis before writing product code, per the plan's
Phase-0 gate — a watchable, legal, affordable Commander game with LLM pilots.

`mage-bench/` is a plain clone of https://github.com/GregorStocks/mage-bench
(gitignored; re-clone with `git clone --depth 1 <url> engine/mage-bench`).
It vendors the full XMage tree plus:

- `Mage.Client.Bridge` — exposes XMage's decision callbacks as MCP tools
- `Mage.Client.Observer` — JavaFX game viewer + ffmpeg recording
- `src/magebench` — Python "puppeteer" orchestrating server, bridge, LLMs

## Commands

```bash
cd mage-bench
# system JDK 25 (java-25-openjdk-devel) is fine; the project compiles --release 21
export PATH="$PWD/../../tools/maven/bin:$HOME/.local/bin:$PATH"

make build                          # full Java build (slow first time)
make run                            # FREE: 2 CPU Jumpstart duel, no API keys
make list-configs                   # available game configs
make run CONFIG=round-robin-commander   # 4 LLM pilots (needs OPENROUTER_API_KEY)
```

Logs land in `~/.mage-bench/logs/game_*/`.

## What we're measuring

1. Cost per game (puppeteer tracks API spend)
2. Wall-clock per turn / per decision
3. Invalid-action rate
4. Qualitative: does multiplayer play look like Commander?

## Our fork

`engine/mage-bench` is a checkout of **github.com/narfman0/mage-bench**, branch
`fullpod`, at the commit in `engine/mage-bench.pin` (`engine/setup-engine.sh`
/ `make engine` clone and check it out). The branch is upstream
GregorStocks/mage-bench plus our fixes as one commit each (PR-shaped: pilot
caching, native Anthropic client, warm-bridge attach, deck-line fallback,
mana-colour auto-pick, `rollback_turns`), plus "engine: refresh vendored
XMage to 1.4.61V1" (upstream's engine merged over mage-bench's delta).

Workflow: commit on `fullpod` in `engine/mage-bench`, `git push fork
fullpod`, write the new HEAD into `engine/mage-bench.pin`, commit that here.
Upstreaming = `git format-patch` of a single commit against upstream
mage-bench master. Engine refresh = merge the next XMage tag the same way
(three-way: vendored snapshot → mage-bench delta → new tag; see
`docs/engine-refresh.md`).

Historical: before 2026-09-15 the same changes lived in
`engine/patches/mage-bench.patch` applied over upstream commit `b81453e8`.

```bash
engine/setup-engine.sh            # clone @ pin, apply patch, uv sync, mvn build
engine/setup-engine.sh --no-build
```

To change a patch: edit inside `engine/mage-bench`, run its checks
(`make check` there, or ruff/mypy/pytest as in the Makefile), then regenerate:

```bash
cd engine/mage-bench && git add -N . && git diff > ../patches/mage-bench.patch && git reset -q
```

What the patch contains and why:

- `src/magebench/pilot/anthropic_native.py` (new) + a provider branch in
  `pilot.py` + `anthropic` dep in pyproject: for provider="anthropic" the
  pilot speaks the native Messages API instead of Anthropic's OpenAI-compat
  endpoint, because the compat endpoint silently ignores `cache_control`
  (measured: $25.75/game, 0 cached tokens). The adapter takes OpenAI-shaped
  requests and returns real `openai` `ChatCompletion` objects, so the loop,
  cost tracking and trace log are untouched. Tests in
  `tests/test_anthropic_native.py`. Note: Haiku 4.5's minimum cacheable prefix
  is 4096 tokens — smaller prefixes silently don't cache (early-game prompts
  are ~3.2k, so expect `cached_tokens: 0` until the context grows).
- Context-cache stability (`pilot_rendering.py`, `pilot_state.py`, `pilot.py`):
  the stock per-message sliding window + 5-render state-summary refresh
  churned the prompt prefix so hard that cache hits collapsed to 5% and
  caching cost MORE than no caching. Patch: the window advances only in
  `CONTEXT_CHUNK` (20-message) steps and the state summary refreshes only at
  chunk boundaries, keeping the prefix byte-stable between rebuilds; and
  `_mark_tail_cache_breakpoint` also marks the true tail so each call reads
  the prior prompt from cache and writes only its delta (3 of 4 allowed
  breakpoints: system, stable-prefix marker, tail). Tests:
  `tests/test_context_cache_stability.py` + updated `tests/test_pilot_context.py`.
- `Mage.Client.Bridge/.../BridgeClient.java` loadDeck: resolve each deck line
  by card NAME via `CardRepository.findCard(name)` when the given (set, number)
  isn't known to XMage. External decklists (Moxfield/Scryfall) carry the newest
  printing, which XMage often lacks, and XMage resolves cards strictly by
  (set, number) — without this an imported deck fails to load ("Card not
  found - Abrade - SOC - 234") and the human seat never joins. Rebuild just
  this module: `mvn -pl Mage.Client.Bridge -DskipTests install`.
- `src/magebench/pilot/pilot.py`: `--table-id` CLI arg so the AI pilot's
  bridge pins the exact table on the shared server (prevents joining a stale
  table). Threaded into `build_bridge_launch_args(table_id=...)`.

Not carried over (was in the original notes, not needed by the server):
Scryfall bulk-data format fix in `Mage.Client` (`ScryfallImageSource` /
`ScryfallApiBulkData`) — only matters for the Swing client's image
downloads; upstream magefree/mage already has its own fix.

## Notes

- LLM access goes through OpenRouter in upstream (`OPENROUTER_API_KEY`).
- Observer/recording is optional; games run headless without it.
