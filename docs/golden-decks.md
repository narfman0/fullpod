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
uv run python -m fullpod_server.deck_gen review <slug> --notes "…" \
    [--swap "Old=New" …] [--plan-replace "old text=new text" …]   # the review, in place
```

The first form drafts (Opus, `FULLPOD_DRAFT_MODEL`) and assembles exactly as
the generated registry always did (`ai-opponents.md` "Generated decks by
bracket" — one `draft_deck`, used by both), then drafts a gameplan (Sonnet)
as the *first* version of the one a person edits, and writes the candidate
into `server/data/golden/`. Nothing is persisted to a store and nothing
reaches a game — review is the whole point.

A committed deck is never overwritten without `--force`: re-drafting one is a
reviewed change. What that refusal is depends on what it would cost to do
again. `--from` is free (the source file is still there), so it is a refusal,
and a `--name`/`--slug` given up front is checked *before* anything is drafted.
A draft is not free and Opus tends to reuse a deck's name, so a collision after
the fact writes the candidate beside the committed deck as
`<slug>.candidate.json` and says so: diff the two, then move it over. That stem
is not a slug, so the registry never serves a draft and `--check` names it as
work in progress rather than as drift.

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
- **Nothing deletes one over HTTP.** The registry is served to everybody, so
  a deck leaves the pool the way it arrived: a commit. There used to be a
  `DELETE /api/ai-decks/{id}` — a 409 on a golden deck, a real delete on a
  generated one — reached by a one-tap × in the lobby's Decks tab, with no
  confirm and no ownership check, which would have removed a shared deck for
  every player (UX review, 2026-09-20). Route, button and client call are gone;
  a `DELETE` is a 405. To retire a golden deck, delete its file in
  `server/data/golden` and deploy; a leftover generated record is removed on
  the box by hand.
- The driver plays the plan that came with the deck (`as_engine_deck` carries
  it), so a golden seat never generates or caches a gameplan.
- A resume carries the plan too. `ai.gameplan` puts the whole plan on the
  append-only stream, and `GameRegistry.resume` reads it back onto the seat,
  so a parked game picks up the plan it was playing: a golden opponent's
  reviewed plan is not quietly regenerated by a park, and no seat's plan
  changes halfway through a game.

**There is no route that drafts a deck.** Owner-only gating would not make a
draft reviewed, and a route that persists one into the served store widens the
pool every player draws from — which is the thing the decision removed. The
one way into the pool is a file committed to `server/data/golden`, and the one
thing that writes a candidate is the CLI.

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

Since 2026-09-29 this is the rule for every deck, not just a golden one: the
player-facing Moxfield sync was removed and nothing in the repo reaches their
site (`docs/decks.md` "The Moxfield link"). What was true here first is now
true everywhere.

## What is in it (2026-09-30)

Nine decks, three per bracket at 2, 3 and 4 — the smaller cut of #16's
coverage matrix ([#42](https://github.com/narfman0/fullpod/issues/42)), each
an Opus draft with a Sonnet plan, read and annotated by hand before it was
committed. The wizard offers exactly these brackets (`OFFERED_BRACKETS` in
`web/src/NewGame.tsx`): bracket 1 is what the precons are, so "Random
precon" is that shelf, and bracket 5 is out of scope for a pool Haiku
pilots. A bracket button is disabled when the box has no deck there — not
"generate one", which stopped being a thing on 2026-09-16.

| Bracket | Deck | Colours | What it does |
|---|---|---|---|
| 2 | Krenko, Mob Boss | R | goblins go wide |
| 2 | Lathril, Blade of the Elves | BG | elf tribal, tokens, drain |
| 2 | Trelasarra, Moon Dancer | GW | lifegain and +1/+1 counters |
| 3 | Meren of Clan Nel Toth | BG | aristocrats, recursion |
| 3 | Kykar, Wind's Fury | URW | spellslinger, spirit tokens |
| 3 | Alela, Artful Provocateur | WUB | artifacts and enchantments, faerie flyers |
| 4 | Yuriko, the Tiger's Shadow | UB | ninjas, top-deck damage |
| 4 | Prosper, Tome-Bound | BR | exile value, treasure |
| 4 | Edgar Markov | WBR | vampire aggro, eminence tokens |

The review each got: the `notes` field (playstyle, speed, the line a Haiku
pilot follows, and what was changed and why), a card-by-card read against
the engine's known misbehaviours (`gh issue list --label engine`) and
against what a pilot that answers one prompt at a time can actually do, and
`deck_gen --check`. A card swapped at review keeps the plan when the plan
never named it, or has the name replaced in the plan too; either way the
hash is recomputed and the swap is written in the notes.

`deck_gen review <slug>` is that edit, so it is never a scratch script
(AGENTS.md, 2026-09-18). It rewrites `<slug>.json` in place (a
`<slug>.candidate` works too): `--notes` replaces the notes whole;
`--swap "Old=New"` replaces the card on its line, keeping the count and an
`SB:` place and taking the index's printing of the new card;
`--plan-replace "old=new"` replaces literal text in the gameplan, every
occurrence. Then it recomputes `gameplan_hash` from the new list, prints
one line per change and what `problems()` says with the card index and
the engine's list, and exits 0 when that is nothing, 1 when it is not.
It refuses — exit 2, nothing written — a swap without `--notes` (the
swap is written there), a swap whose old card is not in the list or
whose new card is unknown or already in it, a `--plan-replace` whose
text is not in the plan, and a swap whose old card the plan still names
(as a whole word, any case) after the replacements: recomputing the hash
over a plan that names a card the deck no longer has would hide exactly
what the hash is there to catch. Two drafts did not
survive that read: an Urza list whose whole plan was an infinite Isochron
Scepter loop (a pilot would run it one engine prompt per iteration, the
shape of #41) was dropped for Edgar Markov, and Prosper's Gravecrawler — an
accidental three-card loop with Phyrexian Altar and Gray Merchant — became
Bloodghast. No two-card infinite is a bracket-3 rule; *no loop a pilot has
to turn by hand* is this registry's rule at every bracket. What each deck has *not* had yet is #16's play test — a CPU game and
a Haiku game — nor a recorded golden game; both are the open half of #42.

**The drafting cap.** The frontier models think before they write, and the
thinking is paid for out of `max_tokens`. The first drafts at a 6,000-token
cap came back with *no text at all* two times in three — six thousand
tokens of deliberation and a `max_tokens` stop before the first brace —
which the CLI reported as "draft is not JSON: ''". `DRAFT_MAX_TOKENS` is
16,000 now (a 100-card list is ~3k tokens; the rest is thinking room), the
gameplan call went from 2,500 to 8,000 for the same reason, and an empty
draft is its own assertion naming the cap, not a parse error.

## Known limits

- Nine decks is a pool, not a table: with one deck per archetype, "Fill the
  table at bracket N" with distinct archetypes (#16) still waits, and two
  seats at the same bracket can be dealt the same deck.
- `{bracket}` still falls back to the decks generated before the decision
  when a golden bracket is empty — brackets 1 and 5 on a box with those
  records — and a bracket with neither is a 409.
- The card-by-card half of the check is not in CI, for the same reason the
  precon check isn't: it needs the Scryfall-derived data the CI job has no
  copy of. `make golden` on an engine pin bump is the compensating habit.
- Win/loss per golden deck from History (spotting duds) is still open work.
