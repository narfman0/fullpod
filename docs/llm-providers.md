# LLM providers (2026-09-17)

Every model call — pilot decisions, gameplans, deck drafts — goes through
one seam, `server/src/fullpod_server/llm/`. "Is an LLM available?" means
"does any configured provider have a key", and switching providers is a
config change: nothing outside `llm/` names a provider, an SDK or a model.

## The seam

`llm.Provider` has a `name`, a `key_env`, a tier→model `defaults` table,
and two calls with one shape: `complete(tier, system, user, *,
max_tokens, timeout, tool=None, cache_system=False)` and its async twin
`acomplete`. Both return a `Completion`: `text`, `tool_input` (the
arguments of the forced tool call when one was asked for), `usage`
(`input_tokens` = the UNCACHED remainder, `output_tokens`, `cache_read`,
`cache_write`), `model`, `provider`, and `usd` when the provider reports
its own charge. `Tool` is the neutral (Anthropic-shaped) description
`name / description / input_schema`; each provider translates it.

Product code names a **tier**, never a model:

| tier | who | Anthropic default | OpenRouter default |
|---|---|---|---|
| `pilot` | one call per decision (`pilot.py`) | `claude-haiku-4-5` | `deepseek/deepseek-v4-flash` |
| `gameplan` | once per decklist, cached (`gameplan.py`) | `claude-sonnet-5` | `anthropic/claude-sonnet-5` |
| `draft` | once per AI deck (`deck_gen.py`) | `claude-opus-5` | `anthropic/claude-opus-5` |
| `changelog` | once per promotion (`changelog.py`) | `claude-haiku-4-5` | `anthropic/claude-haiku-4.5` |
| `review` | once per finished game and seat, cached (`review.py`, `docs/game-review.md`) | `claude-sonnet-5` | `deepseek/deepseek-v4-flash` |

`FULLPOD_PILOT_MODEL` / `FULLPOD_GAMEPLAN_MODEL` / `FULLPOD_DRAFT_MODEL` /
`FULLPOD_CHANGELOG_MODEL` / `FULLPOD_REVIEW_MODEL` override a tier for whichever provider is active
(so an override is a model id in that provider's namespace). The tiers
encode the owner decision of 2026-09-15: Haiku pilots, a stronger model
where the call is one-time and cached. `changelog` stays Haiku — it is
also one call per promotion, but the owner wants the model curating a
short list of player-facing bullets, not writing long-form prose, so
pilot-tier cost is the right budget for it (`docs/changelog.md`).

## Selection

Keys initialize providers and nothing more (owner decision 2026-09-18:
"initializing the LLM systems is decoupled from the features using
them"). `llm.providers()` is every provider whose key resolves; a key
comes from the environment (`""` forces that provider off) or, unset,
from the dev `.env` at the repo root. `llm.provider()` is the active one,
chosen by the **`llm_provider` feature flag** (Admin page, `flags.py`; a
choice flag: `none` / `anthropic` / `openrouter`, default `anthropic`):
the named provider when it has a key; `none` switches LLM features off
with the keys left in place; a provider without a key can't be chosen,
so with one key set that provider is used whatever the flag says, and
with no key LLM features are off. A runtime switch, no redeploy, read on
every call, so it takes effect for the next game, gameplan, draft or
review (a running game keeps the `Provider` its pilot started with).
There is no provider environment variable: per `docs/configuration.md`,
what an operator flips while the server runs is a flag; and the flag
names a provider, not a vendor toggle, so a third provider is one more
choice. `features.llm_enabled()` is
`provider() is not None`; `llm.require()` is the same with an assertion
that names the switch, for code that is only reached when LLM features
are on.

Who may *use* LLM features is the other half of the decoupling, and a
separate gate: `deps.llm_allowed` / `require_llm` — the server switch,
the account's plan, and the **`llm_owner_only` flag**, which holds LLM
opponents, generation and reviews back from every account but the
owner's and the testers' (`soft-launch-auth.md`; the rest see the
controls locked, as on the free plan; `POST`s return 403 with the
reason). Both providers can be configured and warmed while only the
owner and a few testers spend against them.

Callers that generate (`gameplan.get_or_generate`,
`deck_gen.generate_ai_deck`) take a `generate(system, user) -> str`
seam that defaults to the active provider; tests pass a function. The
pilot takes a `Provider` instance and keeps it for the game (the async
client's connection pool lives on it); `tests/helpers.py` has
`FakeProvider`, a scripted one.

## Providers

- **`anthropic`** (`ANTHROPIC_API_KEY`) — the official SDK, sync and async
  clients, the SDK's own retries (2). `cache_system=True` puts a
  prompt-cache breakpoint on the system prompt (the pilot's gameplan
  prefix — `docs/ai-opponents.md`); a `Tool` is a forced `tool_choice`.
  Priced by the rate table in `usage.py`.
- **`openrouter`** (`OPENROUTER_API_KEY`) — the OpenAI-compatible
  chat-completions API over `httpx` (already a dependency; no OpenAI SDK),
  one POST with its own 429/5xx/transport retry (2, backing off 1 s then
  2 s). The system prompt's `cache_control` is passed through to
  Anthropic models and ignored by the rest; a `Tool` becomes a function
  with `tool_choice` forced to it, and its arguments (a JSON string) are
  parsed into `tool_input`. Every response carries `usage.cost` (USD) and
  `prompt_tokens_details.cached_tokens`, so the ledger records the exact
  charge. It is the proof of the seam and the cheapest way to try another
  model family: set `OPENROUTER_API_KEY` (and only it) and
  `FULLPOD_<TIER>_MODEL=<slug>` for the tier under test. The per-turn
  and review models are set distinctly per provider (owner 2026-09-18):
  Anthropic is Haiku per turn and Sonnet for the review; OpenRouter is
  `deepseek/deepseek-v4-flash` for both, for now (the review bake-off is
  `docs/game-review.md` "Tier and cost"). The one-time tiers route to the
  same Claude models as the direct provider.

Adding a provider is one module under `llm/` and one entry in `llm._all()`.

## The ledger

`usage.UsageLedger.record_completion(kind, completion, ...)` writes one row
per call with `provider` and `model`; the price is the provider's own
`usd` when it reports one, else the Anthropic table estimates, else the
row is `priced: false` at $0. Rows from before this seam have no
`provider` and count as `anthropic`. `summary()` adds `by_provider`,
shown in the lobby's usage pill and on the Health page next to today's
spend.

## Known limits

- The `FULLPOD_<TIER>_MODEL` overrides are not per provider: setting one
  and then switching providers means re-setting it in the new namespace.
- OpenRouter's cache-hit accounting depends on the upstream model: the
  ledger's `cache_read` is exact for Anthropic models there and 0 for
  models without prompt caching. Nothing displays a hit rate any more
  (`cost-and-usage.md`); the column only prices the call.
- Only the two providers exist. A direct OpenAI or Gemini provider would
  be a copy of `openrouter.py` with a different base URL and defaults.
