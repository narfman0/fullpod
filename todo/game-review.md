# Game review: an LLM after-action report on one game — turn-by-turn critique where it matters, a final summary always

Owner (2026-09-18): "given a game, I want a review, insight, after action
report, post mortem, where an LLM reviews the game and gives the player
good, actionable feedback in the form of a report. We should get a common
rubric (turn by turn critique whenever significant, and final summary at
a minimum)." Follow-on to `todo/spectate.md`: the viewer is where a game
is looked at, the review is what you read after.

## What exists

- The record is the seed, the decklists and ~100 KB of decisions
  (`docs/replay-notation.md`); the engine's prose actions are ~50 KB for
  a 20-turn 1v1 (`game_events.jsonl`, 223 actions). That is the input —
  never the boards (85–97 % of the stream and not what a reviewer
  reads). The log lines the client renders (`LogText`) are the same prose
  a human would review from.
- Every model call goes through `llm/` by **tier**, never by model
  (`docs/llm-providers.md`); tiers are `pilot | gameplan | draft |
  changelog`. A review is one call per game, cached forever — the
  one-time-generation exception in `AGENTS.md` "Model policy" applies:
  it gets its own tier, `review`, Sonnet by default,
  `FULLPOD_REVIEW_MODEL` to override. A pilot-tier fallback is not worth
  having (a Haiku critique is the kind of feedback nobody acts on).
- The ledger records every call with a `kind`, user and `game_id`
  (`docs/cost-and-usage.md`); `check_budget` (`deps.py`) already gates
  generation with 402. A review is generation: same gate, charged to
  whoever asked for it, `kind: review`.
- Each seat's gameplan (`docs/ai-opponents.md` "Gameplans") says what a
  deck is trying to do — the reviewer needs it for the player's deck
  (was the plan followed?) and, when the record has one, the opponents'.

## The rubric

One rubric for every review, in the prompt as a fixed template (not
composed per call), so two reviews of two games read the same way and a
player learns to expect the sections:

1. **Summary** (always): what happened in three or four sentences —
   who won, the turning point, and the one thing the player should take
   away. Written for the player being reviewed, in the second person.
2. **Turn-by-turn** (only where significant): a list of `{turn, seat,
   what you did, what was better, why}` entries — the reviewer skips
   turns that were fine. "Significant" means the choice changed the
   game's likely outcome: a missed lethal, a mistimed removal, a mulligan
   kept or not, a wrong attack/block, mana spent on the wrong thing,
   a commander cast into open mana. Each entry cites the turn so the
   client can link it to the replay at that stop (`#replay/<id>?at=`
   exists for reports; reuse it).
3. **Patterns**: two or three habits across the game, not single
   moments ("you held removal for the wrong threat three times").
4. **Deck notes** (short, optional): only when the loss was the deck's
   fault more than the pilot's — a hand-off to
   `todo/deck-strengthen.md`, not a decklist critique of its own.

Actionable is the test for every line: a sentence a player can't do
anything with next game is cut. No praise padding; a well-played game
gets a short review that says so.

Ask for the review as a forced tool call (`tool=` on `complete`, the
way gameplans and drafts do) so the sections are fields, not prose to
parse; render on the client. Keep the record's `seq`/turn in the
structured output so links are exact.

## Where it lives

- `review.py` beside `gameplan.py`: build the transcript from the
  record for one **point-of-view seat** (the log is public but the
  reviewed seat's hand, mulligan and hidden choices come from that seat's
  decisions; the prompt must not leak the other humans' hands — the
  record has them), plus the seat's gameplan; one `review`-tier call;
  persist under the game dir (`review-<seat>.json`, with model,
  version, usd) so a second open is free. `REVIEW_VERSION` like
  `GAMEPLAN_VERSION` so a better prompt regenerates lazily on request,
  never unasked.
- `POST /api/games/{id}/review {seat?}` — participant only (the review
  reads the seat's hidden information; a spectator's or a shared link's
  review is a follow-up with a hands-stripped transcript, if wanted at
  all), finished games only (409 while running), `check_budget` and the
  plan gate (`free` → 403 like the other LLM features), cached → 200
  immediately; `GET` returns the cached one or 404. Synchronous is fine
  for one call of this size (measure it: the transcript of a 5 MB game
  is maybe 30 k tokens); if it isn't, this is the first job-shaped
  feature and gets a `status: pending` document and a poll, not a socket.
- Client: a **Review** action on a finished game's History row and at
  the end of the replay/spectate viewer ("What could I have done
  better?"), rendered as a sheet: summary on top, the turn entries with
  "Show me" links that scrub the replay to that stop, patterns, deck
  notes. The usage pill moves as it does for a generated deck.
- Ledger `kind: review`; `GET /api/usage` `by_kind` picks it up for
  free.

## Cost

One Sonnet call of ~20–40 k input tokens and ~2 k output is roughly
$0.10 a review — more than a whole Haiku 1v1 (`docs/cost-and-usage.md`).
That is fine as an opt-in the player presses, not something that runs
at game end, and it is exactly the kind of spend
`todo/pay-as-you-go-credits.md` is for. Record the measured cost in the
doc.

## Not in scope

- Reviewing an AI seat's play (opponent quality is not the goal —
  `AGENTS.md`).
- Multi-game "your tendencies" reports, ratings, coaching plans —
  follow-ups once single-game reviews read well.
- A review while the game is running.

## Done looks like

`docs/game-review.md` (the rubric verbatim, the transcript shape and
what it leaves out, tier and cost, the cache and versioning); this file
deleted; a test with a recorded game fixture that the transcript builder
omits other seats' hands and that the endpoint 409s a live game and
returns the cache the second time; and — the real test — the owner reads
three reviews of their own games on `fullpod-dev` and finds something to
act on in each.
