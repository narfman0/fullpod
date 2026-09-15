# Phase-0/1 spike metrics — Claude-piloted games

## Caching validation result (game_20260914_115055, 1v1 Haiku duel)

After the full fix (native SDK + chunked context window + true-tail
breakpoint): **88% cache hit, 72% cost saving** ($0.232 actual vs $0.828
uncached-equivalent over 76 calls; per-pilot hits 84–89%). Per-call trace
shows textbook incremental caching — one full prefix write, then
`in≈5 / write≈300 (delta) / read=growing prefix` every call, with 4 observed
prefix rebuilds at chunk boundaries after which hits resume. Extrapolated to
the 4-player Commander pod baseline: **~$4–6/game vs the $25.75 uncached
baseline (~5×)**. Further reduction (append-only context in our own loop,
tool-result trimming) is Phase-1 product work.

# Phase-0 metrics — first Claude-piloted Commander pod (baseline)

Game: `~/.mage-bench/logs/game_20260914_100828` — 4× Claude Haiku 4.5 pilots
(provider: anthropic direct), random precons, Commander Free For All.

## Results

| Metric | Value |
|---|---|
| Completed | Yes — 51 turns, winner Haiku Rambler (Nature of the Beast) |
| Wall clock | ~43 min (10:08 → 10:51) |
| LLM calls | 1,004 (Sarge 442, Rambler 343, Lucky 149, Johnny 70) |
| Input tokens | 24,966,149 (cached: **0**) |
| Output tokens | 155,797 |
| **Cost** | **$25.75** (Haiku $1/$5 per MTok; computed from traces — harness pricing is OpenRouter-keyed and reported $0) |
| Avg per decision | ~2.6 s, ~25k input tokens |
| Invalid/errored tool actions | ~2 of 1,004 (~0.2%) |

## Reading

1. **The architecture works.** Full 4-player Commander game, rules-enforced
   start to finish, essentially zero invalid actions. The "LLM chooses among
   engine-enumerated options" pattern is validated.
2. **Cost is exactly the predicted problem, and the levers are visible:**
   - **Zero prompt caching.** Every call re-sent the full prefix at full
     price. mage-bench's OpenAI-compat client never sets Anthropic
     `cache_control`. With Haiku cache reads at $0.10/MTok, most of the 25M
     input tokens would drop ~10× → ballpark $4–6/game with no other change.
   - **Decision-count spread proves the auto-pass thesis.** Sarge burned 442
     calls to Johnny's 70 in the same game — hundreds of those were trivial
     priority passes a heuristic layer should answer for free.
   - **Context growth.** ~25k input tokens per call average means state
     summaries/history accumulate; trimming + snapshotting bounds it.
   - Combined target from the plan (tens of cents/game) still looks
     reachable: caching (~÷8) × auto-pass (~÷2–3) × trimming → $1–2 with
     Haiku pilots; our own Phase-1 decision loop controls all three.
3. **Latency is fine.** 43 min for a 51-turn 4-player pod is faster than a
   human pod; per-decision ~2.6 s is workable with "opponents thinking" UX.

## Follow-ups

- [x] Prompt caching in the pilot loop. Three-part fix, all tested:
      (1) native Anthropic SDK path (`anthropic_native.py`) — the OpenAI-compat
      endpoint silently ignores cache_control; (2) `cache_control` enabled in
      engine/configs/models.json; (3) chunked context-window advance + true-tail
      breakpoint, after game_20260914_111002 measured the stock sliding window
      collapsing hits to 5% ($16.83, worse than uncached $16.10). Early-game
      (pre-churn) hit rates were 39–58%, proving the mechanics.
- [x] Auto-pass: mostly already exists at the bridge layer — only 17% of
      game-1 LLM calls were bare pass_priority (bridge batches "pass until my
      turn/stack"); 75% are real choose_action decisions. No further spike
      work; deeper heuristics belong in the Phase-1 product loop.
- [ ] Hold the Sonnet mixed pod until cached costs are validated (uncached
      Sonnet ≈ 3× input price ≈ $75+/game — pointless burn).
- [ ] Export game + skim decisions for play-quality/politics review.
- Key Phase-1 design lesson: context building owns the cost curve. Keep an
  append-only prefix; volatile state (summaries) at the tail; rebuild rarely
  and deliberately. Testing lesson: validate with short 1v1 duels and unit
  tests on rendered-prompt byte-stability, not full pods.

## Engine future note (2026-09-14)

Rust/WASM feasibility: the Phase engine (phase-rs/phase, MIT/Apache) is the
natural future bet — pure apply(state,action) reducers (ideal for our event
stream/undo), WASM+TS bindings — but card correctness is unproven vs XMage.
Re-evaluate ~mid-2027. Our client/engine boundary (event stream down,
choices up over WS) is engine-agnostic by design, so a swap or per-game A/B
(XMage as correctness oracle) needs no client changes. Rust/WASM for the UI
itself: only if/when a canvas/WebGL table component earns it.
