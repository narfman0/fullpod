# An AI opponent can play one of your own decks — the list you built or a variant of it — with a gameplan generated for that exact list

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

Done looks like: `docs/ai-opponents.md` gains the kind under "Pilots" and
`docs/api.md` the `deck_id` on `OpponentIn`/`SeatDeck`; a server test
seats an LLM opponent with one of the account's decks and sees an
`ai.gameplan` with that list's hash; another refuses a deck that fails
`validate()` for the opponent as it does for the seat; and a wizard
smoke run plays your deck against itself on `fullpod-dev` (CPU pilot,
free) and then with an LLM pilot once, reading the plan it produced.
