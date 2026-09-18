# Review model bake-off: run it — three games reviewed by Sonnet and by DeepSeek Flash, read blind, the table in `docs/game-review.md` filled in

Owner (2026-09-18): compare Claude and DeepSeek Flash on reviews,
quality and cost — Haiku per turn and Sonnet for the review on Anthropic,
Flash for both on OpenRouter for now. The machinery is built
(`docs/game-review.md` "Tier and cost: the bake-off"): each provider
bakes its per-turn and review models in, the review cache is keyed by
model, and the server takes exactly one provider key.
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
3. The same three games, Review again. The Sonnet files stay beside the
   new ones under each game dir.
4. Print the pairs blind — shuffled A/B per game, the key last — as a
   scratch script, not a tool. The owner reads all six and scores each:
   something to act on, and anything invented — a card the player didn't
   have, a line the log doesn't show, a rule that isn't one. Invented
   critique counts against a model more than a dull one.

## Done looks like

The table in `docs/game-review.md` "Tier and cost" filled in (model,
$/review, acted-on, invented, a note); OpenRouter's `review` default in
`llm/openrouter.py` kept or changed from it, with the decision written
into `docs/game-review.md`; this file deleted.
