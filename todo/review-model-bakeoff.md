# Review model bake-off: run it — three games reviewed by Sonnet and by DeepSeek Flash, read blind, the table in `docs/game-review.md` filled in

Owner (2026-09-18): compare Claude and DeepSeek Flash on reviews,
quality and cost — Haiku per turn and Sonnet for the review on Anthropic,
Flash for both on OpenRouter for now. The machinery is built
(`docs/game-review.md` "Tier and cost: the bake-off"): each provider
bakes its per-turn and review models in, the review cache is keyed by
model, and with both keys set the `llm_openrouter` flag on the Admin
page picks the provider at runtime.
What is left is the run and the read.

## The run

1. Owner: `fly secrets set OPENROUTER_API_KEY=…` on `fullpod-dev`
   alongside the Anthropic key (one restart). On the Admin page, turn
   "LLM features for the owner only" on for the duration.
2. With "Model calls through OpenRouter" off, open three finished games
   of the owner's and press Review on each — by API is fine:
   `POST /api/games/{id}/review {}` signed in as the owner
   (`docs/api.md`; the box, never SSH). Note `usd` and `seconds` from
   each response.
3. Flip the flag on; the same three games, Review again. The Sonnet
   files stay beside the new ones under each game dir.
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
