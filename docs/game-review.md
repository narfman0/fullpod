# Game review: an LLM after-action report on one game, for one seat (2026-09-18)

Owner: "given a game, I want a review, insight, after action report, post
mortem, where an LLM reviews the game and gives the player good,
actionable feedback in the form of a report … a common rubric (turn by
turn critique whenever significant, and final summary at a minimum)."
Code: `review.py` (transcript, rubric, the call, the cache),
`routes/review.py`, `Review.tsx` (the sheet), the Review actions in
`Lobby.tsx` (History rows) and `Replay.tsx` (the top bar).

## The rubric

Fixed in the prompt (`review.SYSTEM_PROMPT`) and in the forced tool
call's schema (`review.TOOL`), so every review has the same sections and
a player learns what to expect:

1. **summary** — always. Three or four sentences to the player, second
   person: who won, the turning point, the one thing to take away.
2. **turns** — only where a choice changed the game's likely outcome (a
   missed lethal, a mistimed removal spell, a mulligan kept or shipped
   wrongly, a wrong attack or block, mana on the wrong thing, the
   commander into open mana, a land not played); turns that were fine
   are skipped. Each entry: `turn`, `seq` (the decision it is about —
   "Show me" opens the replay there), `did`, `better` (naming cards the
   player actually had), `why`. At most 12.
3. **patterns** — two or three habits across the game, not moments. At
   most 4.
4. **deck_notes** — only when the loss was the deck's fault more than
   the pilot's; otherwise empty. (The hand-off to
   `docs/deck-strengthen.md`.)

Actionable is the test for every line; the prompt says so and says a
well-played game gets a short review that says so. Accuracy rules as the
gameplan generator's: name only cards in the transcript, never suggest a
card the player didn't have, don't build advice on a card whose text you
aren't sure of.

## The transcript

`build_transcript(events, seat)` renders the record — never the boards —
as text, from the reviewed seat's point of view:

- Players with decks and kinds (human / XMage AI / AI pilot), the
  reviewed one marked; the result; the seat's gameplan when the stream
  carries one (`ai.gameplan` — AI seats only today).
- The game turn by turn: the turn lines as headings; **one `[board]`
  line per turn** (each player's life, cards in hand, battlefield with
  tapped and P/T) from the reviewed seat's first board of the turn — a
  board is 5–10 KB of JSON, this is one line; the log lines
  (`engine.message`, trimmed to 240 chars).
- **Decisions, tagged `#<seq>`.** The reviewed seat's questions with what
  they could choose from (`[could: …]`, up to 12 options — that is their
  hand and their mana; the mulligan question names the hand). **Other
  human seats' questions are left out entirely**: the options would name
  their hand, and the record has it. Everyone's answers (what they did)
  are public and shown.

Size: a 33-turn three-player game is ~107 k chars (~27 k tokens). Over
`MAX_TRANSCRIPT_CHARS` (120 k) the option lists are dropped first, then
the earlier turns (the end of a game is where it was decided).

## The call, the cache, the cost

- Tier `review` — its own tier in `llm/` (`docs/llm-providers.md`).
  One-time, cached: the model-policy exception (`AGENTS.md`), like
  gameplans. The model is baked into each provider's defaults, set
  distinctly from the per-turn model: Anthropic `claude-sonnet-5` (Haiku
  per turn; a Haiku critique is the kind of feedback nobody acts on),
  OpenRouter `deepseek/deepseek-v4-flash` for both — the bake-off below
  asks whether Flash holds up. `FULLPOD_REVIEW_MODEL` overrides, as for
  every tier, but the experiment does not use it — the switch is the
  `llm_provider` flag on the Admin page.
- Forced tool call (`review_game`), so the sections are fields; `seq`s
  the record doesn't have are kept as entries with `seq: null` (no "Show
  me"), blank patterns dropped.
- **Kept with the account, not the game** (owner, 2026-09-18: "someone
  is paying for the LLM review, so we need to persist it … anything they
  pay for stays attached to their account"). The document store,
  collection `reviews`, id `<game_id>:<seat>:<model>` (the model id with
  `/` and `:` as `-`), with `by` (the account that asked), model,
  seconds, usd, transcript size; scoped by `REVIEW_VERSION` (bump when
  the prompt or shape changes — a stale review is regenerated only when
  someone asks again, never unasked). The key includes the model so that
  switching the provider reviews the game again *beside* the first
  review, never over it; `GET` and `POST` look for the document of the
  model this server would review with. `GET` reads the store only.
  Deleting a game's logs (`DELETE …/history`) does not touch it: `GET
  /api/me/reviews` still lists it, with `game: null`, and it opens from
  the account page — only "Show me" and Replay need the record and go
  with it. Reviews written to game dirs before the store
  (`review-<seat>[.<model>].json`, one day's worth) are imported once
  at boot (`import_legacy_reviews`, files kept) with no `by`: they open
  from their game, not from an account.
- Ledger `kind: review`, with `game_id`, `seat` and the account that
  asked; `GET /api/usage` `by_kind` picks it up.
- Measured (2026-09-18, the 33-turn game above, `claude-sonnet-5`):
  **$0.125, 26 s**, 4 turn entries, 3 patterns — and it read like a coach
  (the commander held for twenty turns, the removal spent on creatures
  instead of the recurring engines). Roughly two Haiku 1v1s per review;
  opt-in, never at game end. Synchronous: FastAPI runs it in a thread;
  a game at the transcript cap is ~40 s, under Fly's 60 s proxy
  timeout — the first game that isn't makes this the first job-shaped
  feature (a pending document and a poll).

### Tier and cost: the bake-off

Owner (2026-09-18): compare Claude and DeepSeek Flash on reviews,
quality and cost (Haiku per turn and Sonnet for the review on Anthropic;
Flash for both on OpenRouter for now). The review is the most expensive
call in the product, and the one where a cheap model's weakness —
inventing a card, a line, a rule — would be visible to a player. List prices (OpenRouter, 2026-09-18, per
MTok in/out): `deepseek/deepseek-v4-flash` $0.05/$0.10,
`anthropic/claude-haiku-4.5` $1/$5, `anthropic/claude-sonnet-5` $2/$10;
the 27 k-token review above is ≈ $0.003 / $0.04 / $0.125.

The procedure is the provider switch and nothing else, because each
provider bakes its review model in and the cache is keyed by model. Both
keys set on the box; `llm_owner_only` on if anyone else might press
Review meanwhile:

    Admin → LLM provider: anthropic  → open three finished games, Review
    Admin → LLM provider: openrouter → the same three games, Review

Both documents stay in the store (`GET /api/me/reviews` lists the
owner's pairs); read them blind (a scratch
script that prints them in shuffled order with the key last — a
throwaway, not a tool) and score each: something to act on (the bar the
feature was built to), and anything invented that the log doesn't
support. Sonnet's review of the game above (the `claude-sonnet-5`
document) is one of the three Sonnet reviews.

| model | $/review | acted-on | invented | notes |
|---|---|---|---|---|
| `claude-sonnet-5` | $0.125 | yes (1 of 1) | none seen | 4 turns, 3 patterns, read like a coach |
| `deepseek/deepseek-v4-flash` | — | — | — | not yet run |

The result sets OpenRouter's `review` default (whether Flash is fit for
the per-turn tier is a separate question with its own metric — the
invalid-action rate).

## Routes (`routes/review.py`)

| route | |
|---|---|
| `GET /api/games/{id}/review?seat=` | the cached review for a seat (default: your seat, else the host's), or `404` — never generates |
| `GET /api/me/reviews` | every review you paid for (`by` = you), newest first, each with the game's `GameSummary` while its logs exist, else `null` |
| `POST /api/games/{id}/review {seat?, force?}` | the cached review, or one generated now: `409` until the game is over (running, paused or crashed: the review reads the record whole, every hand in it, `spectate.md`), `403` for anyone who didn't sit at the game (the transcript carries that seat's hand) or a free plan (`require_llm`), `402` past a budget (`check_budget`), `429` past the hourly count of reviews (`credits.md` "How often"), `400` for a non-human seat. `force` regenerates and is the owner's (it spends). A stored review is one document read: the record is read (whole, in a thread) only to write a new one (#132) |

Participants only is the rule even for a public game: `history_visible`
lets a stranger read a public game's replay, but a review is *written
for* a seat and reads that seat's questions. A spectator's or share
link's review (a hands-stripped transcript) is not offered.

## Client

- **History**: a `Review` action on your finished rows (a result, a turn
  played, the LLM feature on). The sheet (`ReviewSheet`) opens over the
  tab: the cached review, or an offer that says what it is and that it
  costs a few cents, then "Reading the game… about half a minute". "Show
  me" on a turn entry opens the replay from your seat scrubbed to that
  decision (`onReplay(gameId, pov, at)` → `#replay/<id>` with `at`, the
  same deep link a problem report uses).
- **The board**: the game-over popup's `Review` button uses History's
  gate and opens the same sheet over the final board. "Show me" opens the
  replay from your seat (`board-ui.md` "Game over").
- **Replay**: `Review` in the top bar once the game is over (not on a
  share link — a stranger can't ask); "Show me" scrubs in place to the
  stop at or before the cited seq and closes the sheet. The seat
  reviewed is the point of view shown.
- **Account** ("Your reviews"): what you paid for, one row per review —
  the game's decks (or "logs deleted"), the date, the price, the result;
  **Open** shows the review (the sheet is handed the document, no fetch),
  **Replay** opens the game from your seat while it exists. The account
  sheet scrolls now (it didn't; playmats plus reports already ran past a
  phone's height).
- Mana symbols in the text render through `ManaText`. Errors show the
  server's reason (the plan gate, a budget, a running game).

## Tests

`tests/test_review.py`: the transcript shows the reviewed seat its own
questions (hand and options) and never another human's, one board line
per turn, everyone's answers; `review_game` calls the `review` tier with
the tool, keeps an unknown seq as an entry without a link, caches, and a
second call is free; the route 403s a stranger and a free-plan
participant, 404s with nothing cached (nothing spent), generates once for
a pro participant and serves the cache after (the ledger has the row),
400s a non-human seat, ignores a non-owner's `force`, 409s a running
game. Checked in a browser at 1200 and 390 px on the dev game's real
review (sheet over History, Show me into the replay, sheet over the
replay).

## Known limits

- A human seat has no gameplan in the stream, so the reviewer reads the
  deck from what was cast; the registry's gameplan for a known deck is
  the obvious next input.
- The transcript is text the model reads once; there is no second pass
  checking its claims against the record beyond the `seq` filter. Read a
  review as a coach's opinion, with the replay one tap away.
- One review per seat per game version; no "review it again with a
  different question", no multi-game reports (listed as follow-ups when
  the feature landed, 2026-09-18; open a file if wanted).
- An attackers decision's label is the engine's ids ("Attack with p68,
  p6, p124"); the log lines right after name the creatures, so the model
  copes, but a named label would read better.
