# An AI opponent can play one of your own decks — the list you built or a variant of it — following a gameplan generated for that list, or one you wrote yourself

Today an AI seat's deck comes from the registry only: `OpponentIn` takes a
`precon_id`, an `ai_deck_id`, a `{bracket}` or `{}` (`docs/api.md`
`POST /api/games`), and a table's host control has the same kinds
(`SeatDeck.kind`, `POST /api/tables/{code}/ai`). Your own decks are
something only *you* can sit down with (`SeatIn.deck_id`). So the thing a
player most wants to test — "how does my deck play against itself", or
against the tuned-up version I am considering, or against my friend's list
I pasted in — is not possible, though every piece of it exists.

## What it should do

- **Pick one of your decks for an AI seat.** `OpponentIn` and `SeatDeck`
  grow `deck_id`, one of the caller's decks (`DeckStore`, the same
  ownership check `SeatIn.deck_id` makes), as a fifth kind alongside the
  registry ones. It goes through the exact path your own seat's deck
  does: `canonicalize()` + `validate()` (a deck that fails to validate
  is refused for the opponent the way it is for you — same
  `commander_error`, same unsupported-card check), the `.dck` writer,
  the engine's deck importer with the chosen printings. Nothing new
  reaches the engine.
- **"A version of your deck" is just another deck.** Customising is the
  deckbuilder, which already exists: clone or edit the list, save it
  under its own `deck_id`, hand that id to the opponent. No fork/branch
  concept in the game; a variant is a saved deck. (The lobby may want a
  "Duplicate" on a deck row so the variant is one click; today a
  duplicate is a re-import of the exported text.)
- **The gameplan is generated for that list, cached by its hash.**
  Nothing new here either: `_prepare_gameplan` (`xmage_game.py`) already
  calls `gameplan.get_or_generate` on any LLM seat whose deck carries no
  reviewed plan, keyed by `deck_hash` and scoped by `GAMEPLAN_VERSION`,
  Sonnet (`FULLPOD_GAMEPLAN_MODEL`). A CPU seat (the default) needs no
  plan and costs nothing. The plan streams as `ai.gameplan` like any
  other, so the player reads how the model understood their deck — that
  is half the point of the feature.
- **The plan is yours to change** (below): a deck can carry a written
  gameplan that wins over the generated one, the way a golden deck's does.
- **Both pilots work.** CPU by default, `cpu: false` for an LLM pilot,
  mixed tables, and the table host's AI control, all unchanged in shape.

## The New game wizard and the table

Wherever an AI seat's deck is chosen (the wizard's opponent picker; the
host's "Add AI" on a table) the list of choices gets "Your decks" next to
precons and opponent decks, showing the same rows the lobby shelf shows
(name, commander, bracket estimate, the Moxfield link if any). The
game's `ai_decks: [name]` and the seat's `seat.joined` deck name are the
deck's name; two seats on the same list — you and the mirror — read as
the same name today, so the opponent's seat label needs a way to say
which is which ("Lord Windgrace (AI)" or the player name is enough;
`todo/seat-identity-is-an-id-not-a-name.md` is the deeper fix and this
must not depend on it).

## Your gameplan is yours to edit (owner direction, 2026-09-25)

It is your deck, so the plan its pilot follows is yours too. Today a plan
is a cache entry keyed by the list's hash (`gameplans` collection), shown
only as `ai.gameplan` mid-game and on a golden deck's read view; nobody
can read one for their own deck before a game, and an edit to the cache
would be everybody's. The golden decks already have the right shape — a
person-reviewed plan that travels *with the deck* and wins over the cache
in `_prepare_gameplan` (`deck.get("gameplan")`) — so a player's deck gets
the same:

- **`Deck.gameplan`**, optional free text on the deck record, saved and
  sent like `considering` (`POST /api/decks {gameplan}`, empty = none; an
  old record reads as none). It goes with the deck into a game: an AI
  seat handed a `deck_id` whose record carries a plan uses that plan and
  generates nothing, exactly as a golden seat does; a deck without one
  falls through to the cached/generated plan as now.
- **A "Gameplan" tab in the deckbuilder**: a text editor with the plan's
  sections as the starting structure (identity, win conditions, key
  pieces, mulligan guide, sequencing, tutor targets, interaction,
  don'ts — `gameplan.build_prompt`'s headings), a **Generate** button
  that fills it from the model (the same `get_or_generate` call, so a
  list already planned is free; a new list is one Sonnet call, the same
  cost note as below) and leaves the text yours to change, and **Reset**
  back to generated. Edits save with the deck.
- **Stale is visible, not fatal.** The record keeps the
  `gameplan_hash` the plan was written or generated for; when the list
  no longer matches, the tab says "written for an earlier version of
  this list" and offers Generate, and the seat still uses the plan as
  written — a person's plan that cites a card they cut is their call,
  the way a golden plan is the reviewer's.
- **Bounded.** The plan sits in the pilot's cached prompt prefix; cap it
  (a few thousand words, refused above, the way the model's own plans run
  ~900) so a pasted novel does not become a per-call bill.
- **Strengthen reads it** (`docs/deck-strengthen.md`): it already takes a
  cached plan as the deck's intent; a plan the player wrote is better
  intent and should be preferred over the cache.
- **What the pilot is told is still on the record.** `ai.gameplan`
  streams the plan as played whether generated or written, so a replay
  and the pilot log show what the model was following.

Accuracy rules (cite only listed cards, no invented combos) apply to the
model's output, not to a person's text; the engine still owns legality,
so the worst a wrong plan does is play badly. Cross-account sharing of a
plan, a plan on a precon clone, and a plan per pilot tier are out of
scope; a plan is a field on your deck.

## Things to decide while building

- **Cost.** This is the first place a *player's* action spends a Sonnet
  call: every never-seen list is one gameplan (~900 words out, the
  decklist in). The cache by hash means the same list is paid once, but
  a deck edited in the builder between games is a new hash every time.
  Fine for the Haiku-only dev period (owner model policy, `AGENTS.md`);
  before a public host it needs the same per-account rate limit the
  Moxfield sync has (429), and the ledger entry it already writes
  (`docs/cost-and-usage.md`) should attribute the plan to the account
  that caused it, not to the game alone.
- **Whose deck is in the record.** A game record and a replay reference
  the opponent's deck by kind and id (`game.py` `resume` reads
  `ai_deck_id` back off `seat.joined`); a `deck_id` the player later
  deletes or edits must not break a resume or a replay. The seat's
  `.dck` and gameplan already live in the game dir and the stream, so
  the record should carry the list as played (as it does for a golden
  deck's plan) and treat `deck_id` as provenance, not a live pointer.
- **Privacy.** Your decks are yours; an AI seat playing one in a
  `public` solo game shows the list to spectators the way any AI seat's
  deck shows. That is the same exposure as sitting down with it
  yourself, so no new rule — but say so in `docs/decks.md`.
- **Not deck generation.** This does not reopen the 2026-09-16 decision:
  no model writes a decklist, nothing is drafted; the player supplies
  the list and the only generated thing is the plan, which the pilot
  already generates for any unreviewed list.

Done looks like: `docs/ai-opponents.md` gains the kind under "Pilots",
`docs/api.md` the `deck_id` on `OpponentIn`/`SeatDeck` and `gameplan` on the
deck body, `docs/decks.md` the Gameplan tab; a test seats an LLM opponent with
a deck carrying a written plan and sees that plan, not a generated one, on
`ai.gameplan`; a server test
seats an LLM opponent with one of the account's decks and sees an
`ai.gameplan` with that list's hash; another refuses a deck that fails
`validate()` for the opponent as it does for the seat; and a wizard
smoke run plays your deck against itself on `fullpod-dev` (CPU pilot,
free) and then with an LLM pilot once, reading the plan it produced.
