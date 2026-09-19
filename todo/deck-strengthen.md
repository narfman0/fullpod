# Make this deck stronger: an LLM pass over one of your decks that proposes concrete swaps, applied by you in the deckbuilder

Owner (2026-09-18): "another follow-on task could be another action to
'make this deck stronger'." Follow-on to `todo/game-review.md` (whose
"Deck notes" section hands off here) and, like it, opt-in generation a
player presses and pays for (`todo/pay-as-you-go-credits.md`).

## The decision this has to respect

Deck **generation** is not a player-facing feature (owner, 2026-09-16;
`todo/golden-decks-authoring-pipeline.md`): a two-minute Opus draft
landing straight in a game was pulled out of the user path on purpose.
This task is different in kind and must stay so: it reads a deck the
player already has and returns **advice** — a report with proposed swaps
and reasons — that the player applies (or not) card by card in the
deckbuilder. Nothing here writes a decklist, generates a gameplan, or
puts a deck into the registry. If it drifts toward "press to get a
better deck", stop and re-read the decision.

## What exists

- Decks, the card index (oracle text, colour identity, `game_changer`,
  `edhrec_rank`, legalities), validation and the bracket estimator
  (`docs/decks.md`, `decks.py`, `brackets.py`); Moxfield sync
  (`docs/decks.md` "Moxfield sync") for where most decks come from.
- The drafting prompts in `deck_gen.py` already encode what a coherent
  deck looks like per bracket (curve, ramp/draw/removal counts, GC budget,
  archetype) — the same knowledge, pointed at critique instead of
  construction. The gameplan for the deck, if one is cached
  (`gameplan.py`), says what the deck is *trying* to do; the pass should
  take it as the intent unless the player says otherwise.
- Game history: the player's games with this deck (`GET /api/games`
  rows carry seats and decks) and their reviews once
  `todo/game-review.md` lands — a deck that keeps losing the same way is
  better evidence than a decklist alone.

## What to build

- `POST /api/decks/{id}/strengthen {bracket?, goal?}` — the deck's owner,
  plan- and budget-gated like the other generation, one `draft`-tier
  call (Opus: "Haiku shouldn't build decks", and this is deck-building
  knowledge) with a forced tool call returning
  `{assessment, target_bracket, swaps: [{out, in, why}], keep: [names],
  warnings}` — `out` and `in` are exact card names the index knows.
  Validate every `in` (legal in Commander, in colour identity, not
  already in the deck, XMage-implemented — `xmage_cards.py`) before
  showing it, and drop or flag the ones that fail rather than trusting
  the model. Cap swaps at ~10; a report that rewrites half the deck is
  the generator wearing a hat. `goal` is free text from the player
  ("more interaction", "stay in bracket 2", "faster") and `bracket` the
  target, default the estimator's current bracket — never higher
  unasked.
- Cache by `(decklist hash, bracket, goal)` under the deck's dir with
  model, version and usd, so re-opening is free and changing one card
  invalidates.
- Client: **Strengthen** on the deck in the Decks tab and the deckbuilder
  → a sheet: the assessment, each swap as a row with both cards
  (`CardPeek`) and an **Apply** that makes that one change in the
  deckbuilder (the player is still editing their deck; nothing saves
  until they do), the warnings. Whatever the estimator flags after a
  swap (GC count, bracket) shows the way it does today.

## Cost and guardrails

One Opus call, ~10 k in / ~2 k out: on the order of $0.30. Opt-in,
cached, budget-gated, one at a time per deck (409 while one runs);
synchronous unless it turns out slow enough to time out through Fly's
proxy, in which case it shares whatever job shape the review grew.

## Not in scope

- Generating a deck from a commander (that is the authoring pipeline).
- Auto-applying swaps, "accept all", or writing back to Moxfield.
- Price-aware suggestions (no price data in the index; a follow-up if
  wanted, and one that has to read Scryfall's price terms first).

## Done looks like

`docs/deck-strengthen.md` (the boundary with generation restated, the
output shape, validation, cache, cost); this file deleted; tests that
every `in` shown was validated and that the owner-only/plan/budget gates
hold; and the owner tries it on two of their own decks and would apply at
least one swap from each.
