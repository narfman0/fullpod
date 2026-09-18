# Review model bake-off: run it — three games reviewed by Haiku and by DeepSeek Flash, read blind, the table in `docs/game-review.md` filled in

Owner (2026-09-18): "compare Haiku and DeepSeek Flash, quality and
cost." The machinery is built (`docs/game-review.md` "Tier and cost: the
bake-off"): each provider bakes its review model in — Anthropic
`claude-haiku-4-5`, OpenRouter `deepseek/deepseek-v4-flash` — the review
cache is keyed by model, and the server takes exactly one provider key.
What is left is the run and the read.

## The run

1. On `fullpod-dev` with `ANTHROPIC_API_KEY` set (today's state), open
   three finished games of the owner's and press Review on each — by API
   is fine: `POST /api/games/{id}/review {}` signed in as the owner
   (`docs/api.md`; the box, never SSH). Note `usd` and `seconds` from
   each response.
2. Owner: `fly secrets unset ANTHROPIC_API_KEY` and `fly secrets set
   OPENROUTER_API_KEY=…` (one restart; between sessions). Confirm
   `/api/status` says LLM is on — with both set the box refuses to boot,
   by design.
3. The same three games, Review again. The Haiku files stay beside the
   new ones under each game dir.
4. Print the pairs blind — shuffled A/B per game, the key last — as a
   scratch script, not a tool. The owner reads all six (plus the Sonnet
   review of the 33-turn game as the reference bar) and scores each:
   something to act on, and anything invented — a card the player didn't
   have, a line the log doesn't show, a rule that isn't one. Invented
   critique counts against a model more than a dull one.

## Done looks like

The table in `docs/game-review.md` "Tier and cost" filled in (model,
$/review, acted-on, invented, a note); the `review` defaults set from it
in `llm/anthropic.py` and `llm/openrouter.py` and the "mid-bake-off"
wording in `docs/llm-providers.md`, `docs/configuration.md` and
`docs/game-review.md` replaced by the decision; this file deleted.
