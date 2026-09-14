# Phase-0 spike

Goal: validate the whole thesis before writing product code, per the plan's
Phase-0 gate — a watchable, legal, affordable Commander game with LLM pilots.

`mage-bench/` is a plain clone of https://github.com/GregorStocks/mage-bench
(gitignored; re-clone with `git clone --depth 1 <url> spike/mage-bench`).
It vendors the full XMage tree plus:

- `Mage.Client.Bridge` — exposes XMage's decision callbacks as MCP tools
- `Mage.Client.Observer` — JavaFX game viewer + ffmpeg recording
- `src/magebench` — Python "puppeteer" orchestrating server, bridge, LLMs

## Commands

```bash
cd mage-bench
export JAVA_HOME="$PWD/../../tools/jdk"   # system Java is JRE-only (no javac)
export PATH="$JAVA_HOME/bin:$PWD/../../tools/maven/bin:$HOME/.local/bin:$PATH"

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

## Local patches to the clone

A re-clone loses these; reapply if needed.

- `src/magebench/pilot/anthropic_native.py` (new) + a provider branch in
  `pilot.py` + `anthropic` dep in pyproject: for provider="anthropic" the
  pilot now speaks the native Messages API instead of Anthropic's OpenAI-compat
  endpoint, because the compat endpoint silently ignores `cache_control`
  (measured: $25.75/game, 0 cached tokens). Tests in
  `tests/test_anthropic_native.py` (8 tests; ruff+mypy clean). Note: Haiku 4.5's
  minimum cacheable prefix is 4096 tokens — smaller prefixes silently don't
  cache (this is per-model and not monotonic across generations).
- `spike/configs/models.json` sets `cache_control: {"type": "ephemeral"}` on
  both fp presets, which the harness threads through to the breakpoints.
- Context-cache stability (`pilot_rendering.py`, `pilot_state.py`, `pilot.py`):
  measured in game_20260914_111002, the stock per-message sliding summarization
  window + 5-render state-summary refresh churned the prompt prefix so hard
  that cache hits collapsed to 5% and caching cost MORE than no caching
  ($16.83 vs $16.10 uncached-equivalent). Patch: the window advances only in
  CONTEXT_CHUNK (20-message) steps and the state summary refreshes only at
  chunk boundaries, keeping the prefix byte-stable between rebuilds; and
  `_mark_tail_cache_breakpoint` now also marks the true tail so each call
  reads the prior prompt from cache and writes only its delta (3 of 4 allowed
  breakpoints: system, stable-prefix marker, tail). Tests:
  `tests/test_context_cache_stability.py` + updated `tests/test_pilot_context.py`.

- `Mage.Client/.../ScryfallImageSource.java` + `ScryfallApiBulkData.java`:
  Scryfall's bulk-data API now serves gzipped JSONL (`jsonl_download_uri` +
  `compressed_size`); the vendored snapshot only understood the old
  `download_uri` JSON-array format, so card-image downloads failed with
  "Unknown bulk info format". Patched to accept both. Upstream magefree/mage
  master already carries its own version of this fix, so a future sync of the
  mage-bench fork supersedes our patch.

- `Mage.Client.Bridge/.../BridgeClient.java` loadDeck: resolve each deck line
  by card NAME against XMage's CardRepository when the given (set, number)
  isn't in XMage's DB. External decklists (Moxfield/Scryfall) carry the newest
  printing, which XMage often lacks; XMage resolves cards strictly by
  (set, number) with no name fallback, so without this an imported deck fails
  to load ("Card not found - Abrade - SOC - 234") and the human seat never
  joins. Rebuild: `mvn -pl Mage.Client.Bridge -am -DskipTests install`.
- `src/magebench/pilot/pilot.py`: added `--table-id` CLI arg so the AI pilot's
  bridge pins the exact table on the shared server (prevents joining a stale
  table). Threaded into `build_bridge_launch_args(table_id=...)`.

## Notes

- LLM access goes through OpenRouter in upstream (`OPENROUTER_API_KEY`).
- Observer/recording is optional; games run headless without it.
