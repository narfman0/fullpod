# Golden decks and the authoring pipeline — design (as built, 2026-09-19)

How an opponent deck is made, checked and served. Deck generation is **not**
a player-facing feature (owner decision, 2026-09-16): a deck reaches a game
through a registry in the repo, and the way a new one gets there is a person
running a CLI, reading what it wrote, and committing it. Code:
`golden_decks.py` (the registry and its invariant), `deck_gen.py` (the
authoring CLI and the draft it shares with the older generated registry),
`routes/decks.py` and `routes/games.py` (what is served),
`tests/test_golden_decks.py` (what CI holds every file to).

## What a golden deck is

One `server/data/golden/<slug>.json`, committed like a precon next door:

```json
{"name": "…", "bracket": 3, "archetype": "aristocrats",
 "notes": "playstyle: aggression, interaction, politics, speed",
 "provenance": "where this list came from",
 "cards": ["1 [LCC:300] Sol Ring", "…", "SB: 1 [C20:2] Meren of Clan Nel Toth"],
 "gameplan": "## Deck identity\n…", "gameplan_hash": "<the decklist's hash>"}
```

The record is the list **and** the plan a person read against that exact
list. Anything carrying only the list is an input, never the record: a plan
that describes a deck which no longer exists is worse for a Haiku pilot than
no plan at all. The commander is wherever the `SB:` lines say it is — one
source of truth, the same rule the precon registry uses.

`gameplan_hash` is `gameplan.decklist_hash`: the sorted list alone, with no
plan version in it. A new plan prompt (`GAMEPLAN_VERSION`) does not make a
person's review stale; an edited list does, and then CI says so.

## Generate by CLI, not by panel

```
uv run python -m fullpod_server.deck_gen --commander "Meren of Clan Nel Toth" --bracket 3
uv run python -m fullpod_server.deck_gen --from list.txt --bracket 3 --provenance "…"
uv run python -m fullpod_server.deck_gen --check        # re-validate what is committed
```

The first form drafts (Opus, `FULLPOD_DRAFT_MODEL`) and assembles exactly as
the generated registry always did (`ai-opponents.md` "Generated decks by
bracket" — one `draft_deck`, used by both), then drafts a gameplan (Sonnet)
as the *first* version of the one a person edits, and writes the candidate
into `server/data/golden/`. It refuses to overwrite a committed deck without
`--force`: re-drafting one is a reviewed change. Nothing is persisted to a
store and nothing reaches a game — review is the whole point.

Why a CLI and not a panel: generation is two frontier-model calls and one to
two minutes, which Fly's proxy would time out; a panel on a box would write
to a volume that has to be hand-copied back; and an unbounded Opus spend
behind a player's click is exactly the shape the decision removed. The same
standing as `precon_sync` and `preprocess`: one operator, rarely, output in
git.

**Not a build step.** Drafting is non-deterministic and costs money —
generating at image build would produce a different deck on every cold
build. Committed artifacts, not build outputs, consistent with
`derived-data.md`'s one-derivation-per-artifact rule.

## What CI checks

`golden_decks.problems()` is the invariant, in two depths:

- **Without card data** — the structure (the fields an author fills in, 100
  cards, a commander on an `SB:` line, a bracket of 1–5), the gameplan's
  sections, and the hash: the plan was reviewed against *this* list.
  `tests/test_golden_decks.py` runs it over every committed file on every
  run, so `make check` (and CI) fails on a list edited without its plan.
- **With the card index and the engine's list** — every card in the index
  and implemented by the engine, the bracket estimator no higher than the
  bracket the deck claims, and the game-changer count inside that bracket's
  budget. `make golden` (`deck_gen --check`) is that half; it needs `make
  data`, which CI deliberately does not have (`ci.yml`). Run it on an engine
  pin bump, next to `make precons CHECK=--check`.

The estimator reads a list's ceiling, not its floor: a bracket-3 deck may
well estimate at 1. What the check catches is a deck that has drifted
*above* what it claims, because that is the seat a table actually gets.

## A golden game per golden deck

`python -m fullpod_server.goldens record <name> --deck <golden slug> --deck
<opponent>` records the deck's own golden game (`engine.md` "Golden games"):
`--deck` resolves a golden deck slug the way it already resolves a precon
slug. Committed with the deck and replayed by `make goldens` on every engine
pin bump, it is the deck's proof that it still runs, and that the seat still
renders its cards the same, on the next engine.

## How a golden deck reaches a game

The registry is served wherever the generated decks are — one lookup,
`Services.ai_deck`, tries the golden registry (by slug) and then the decks
generated while generation was a panel:

- `GET /api/ai-decks` lists golden decks first, each with `golden: true`;
  `GET /api/ai-decks/{id}` returns one in the same record shape a generated
  deck has, so the read-only deck view and Clone work unchanged.
- An AI seat's `{ai_deck_id}` and a seat's own `{ai_deck_id}` resolve
  through the same lookup; `{bracket}` prefers a golden deck of that bracket
  and falls back to a generated one.
- **Nothing generates at request time.** A bracket with no deck is a 409
  naming the registry, not a two-minute draft (it used to be one).
- `DELETE /api/ai-decks/{slug}` on a golden deck is a 409: it lives in the
  repo and goes away in a commit.
- The driver plays the plan that came with the deck (`as_engine_deck` carries
  it), so a golden seat never generates or caches a gameplan.

`POST /api/ai-decks` — the old panel's route — is **owner-only**. It is kept
because the same draft is still the fastest way for the owner to get a
candidate out of a box that already has the card index built, and because
one code path drafts decks rather than two; it is no longer reachable from
the client, which has no generate box any more. On a deployed box it is of
little use (the proxy times out long before a draft finishes) — the CLI is
the supported path.

## Moxfield is an export, not a sync

Verified 2026-09-16: `api2.moxfield.com` returns Cloudflare 403 —
programmatic access needs a partner agreement and scraping is against their
terms, so there is no automated sync to build and none is built. The half
that works is the export: edit in a Moxfield folder, export the deck as
`.txt`, and hand it to `deck_gen --from <file> --provenance "…"`, which
reads it through `decks.parse_decklist` (Moxfield's `(SET) NUM` printings
included), attaches a gameplan draft and writes the candidate.
`--provenance` is required there: a committed list says where it came from.
One-way and manual on purpose — a list that drifts upstream without its
gameplan being re-reviewed is the failure this pipeline exists to prevent.

## Known limits

- The registry ships empty: the decks themselves are the owner's spend and
  the owner's review (`todo/golden-opponents.md` is the coverage matrix).
  Until it has entries, `{bracket}` opponents fall back to the decks
  generated before the decision, and a bracket with neither is a 409.
- The card-by-card half of the check is not in CI, for the same reason the
  precon check isn't: it needs the Scryfall-derived data the CI job has no
  copy of. `make golden` on an engine pin bump is the compensating habit.
- Win/loss per golden deck from History (spotting duds) is still open work.
