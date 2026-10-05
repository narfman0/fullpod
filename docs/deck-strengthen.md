# Make this deck stronger: an LLM pass over one of your decks (2026-09-19)

Owner: "another follow-on task could be another action to 'make this deck
stronger'." A player presses it on a deck they own and gets a **report**: an
assessment, a handful of concrete swaps with reasons, the cards to keep, and
what the server refused to show. They apply the swaps one at a time in the
deckbuilder, or none of them. Code: `strengthen.py` (the prompt, the
validation, the cache), the two routes in `routes/decks.py`,
`Strengthen.tsx` (the sheet), the Strengthen actions in `Deckbuilder.tsx`
and the deck cards in `Lobby.tsx`.

## The line this feature stands on

Deck **generation** is not a player-facing feature (owner, 2026-09-16): a
two-minute Opus draft landing straight in a game was pulled out of the user
path on purpose, and `deck_gen` is an authoring CLI whose output is reviewed
and committed. This is different in kind and stays so:

- It reads a deck the player already has and returns advice about it.
- It never writes a decklist, never generates a gameplan, never touches the
  registry, and never edits the deck — the server's answer is a document.
- The only thing that changes a list is the player pressing **Apply** on one
  swap, in the builder, with Save still ahead of them.

If it ever drifts toward "press to get a better deck", that is the line it
crossed.

## The report

One forced tool call (`strengthen_deck`), so the shape is fixed:
`{assessment, target_bracket, swaps: [{out, in, why}], keep, warnings}`.

- **assessment** — three to five sentences to the owner: what the deck is
  trying to do, what it does well, where it is weakest.
- **swaps** — at most `MAX_SWAPS` (10), best first. A report that rewrites
  half the deck is the generator wearing a hat. The sheet labels them with the
  bracket they were filtered at (the one asked for), never the model's own
  `target_bracket`.
- **keep** — cards carrying the deck, filtered to names the deck actually
  has.
- **warnings** — the model's own notes, plus one line per suggestion the
  server dropped, saying why.

The prompt (`strengthen.SYSTEM_PROMPT`) carries the same knowledge the
drafting prompts encode — roughly 10 ramp, 8–10 card advantage, 8–10
interaction, a sane curve, the rest synergy — pointed at critique instead of
construction, plus bracket discipline and the accuracy rules the gameplan
generator uses. The user message is the deck with oracle text, the
commander, the estimator's current reading of the list, the player's `goal`
in their own words, and the deck's **gameplan** — what the deck is
*trying* to do, taken as the intent: the one the player wrote onto the deck
(`Deck.gameplan`, `decks.md` "Gameplan", since 2026-09-25 — their word
beats a generated guess) when there is one, else the cached generated plan
(`gameplan.py`). A gameplan is never generated for this; a miss just means
the model reads the list. Known limit: the report's cache key is the list,
bracket and goal, so rewriting the plan alone does not make a new report.

## Validation: nothing reaches the player on the model's word

`check_swaps` re-derives every swap before it is shown. `out` must be a
mainboard card of this deck; `in` must pass all of:

| check | source |
|---|---|
| resolves to a real card | the card index (`card_data.CardIndex.get`, folded and case-insensitive) |
| legal in Commander | the index's `commander_legal` |
| inside the commander's colour identity | the commander's `color_identity` — an **empty** identity is colourless, not "no identity": under Kozilek every coloured card is out, the same card `decks.validate` would flag. The check is skipped only when no commander resolves in the index, because then there is nothing to judge by |
| not already in the deck | the deck's own list, commanders included |
| implemented in the engine | `xmage_cards.is_implemented` — a deck with an unimplemented card won't load |
| at or under the target bracket | `brackets.allowed_in_bracket` — no game changer below 3, no mass land denial or extra-turn chain below 4 |

A failure is a drop, not a flag on a shown swap, and the reason is appended
to `warnings` ("Skipped Filler 2 → Rhystic Study: outside the commander's
colour identity."). The same `out` or `in` twice is one swap. What survives
is capped at `MAX_SWAPS`.

## Bracket and goal

`bracket` defaults to the estimator's reading of the list
(`brackets.estimate_bracket`) — **never higher unasked**; a player who wants
a bracket-3 answer for a bracket-2 deck asks for it. `goal` is free text
("more interaction", "stay in bracket 2", "faster"), normalized (whitespace
collapsed, 200 chars) so it is a stable cache key.

## The call, the cache, the cost

- Tier `draft` — the frontier model (Opus on Anthropic; `FULLPOD_DRAFT_MODEL`
  overrides), the model-policy exception for one-time cached generation:
  "Haiku shouldn't build decks", and this is deck-building knowledge.
- **Cached by (decklist hash, bracket, goal)**, scoped by
  `STRENGTHEN_VERSION`: document store, collection `strengthen`, id
  `<deck_id>:<key>`, with the account that asked (`by`), model, seconds and
  usd. Asking the same thing again is free. The document also carries the
  `list_hash` alone, which is what re-opening the sheet reads (`latest_for`):
  the newest report about the deck **as it now stands**, whatever goal it was
  asked with. Changing one card in the deck changes that hash, so every report
  about the old list stops being current — a stale report is a miss rather
  than old advice.
- Ledger `kind: strengthen` against the account that asked; `GET /api/usage`
  `by_kind` picks it up. Which deck it was for is on the report, not the
  usage row (that row's refs are games).
- Credits (`docs/credits.md`): `ESTIMATE_USD["strengthen"]` = $0.30, the
  affordability check (`check_budget(svc, ident, "strengthen")`) and the
  price quoted in the sheet. No reservation — a one-call action is charged
  when it lands, like a review.
- One pass per deck at a time (`strengthen.only_one`): a second press while
  one runs is a 409, not a second Opus call. Synchronous, in a thread; if a
  pass ever runs long enough to hit Fly's 60 s proxy timeout it shares
  whatever job shape the review grows.

Expected ~10 k in / ~2 k out. Not yet measured against a real Opus call —
the estimate is the file's, and the first real run on the box replaces this
sentence with the number.

## Routes (`routes/decks.py`)

| route | |
|---|---|
| `GET /api/decks/{id}/strengthen` | the newest report about this deck as it now stands, whatever it was asked with, or `404` — never generates, never spends |
| `POST /api/decks/{id}/strengthen {bracket?, goal?}` | the cached report, or one generated now: `404` for a deck that isn't yours, `400` for a bracket outside 1–5, `403` for a free plan (`require_llm`), `402` past a budget or balance, `429` past the hourly count of passes (`credits.md` "How often"), `409` while a pass for this deck runs |

Your own decks only, both ways: the report is about a list you own and is
charged to you.

## Client

- **Decks tab**: a `Strengthen` action on each of your deck cards (LLM
  features on). It opens the deck in the builder with the sheet up — Apply
  edits the open deck, so that is where the report belongs.
- **Deckbuilder**: `✦ Strengthen` in the header of your own deck, off until
  the open list *is* the stored one — the report is keyed by the stored list,
  so a never-saved deck ("Save the deck first") and a deck with unsaved edits
  ("Save your changes first") both wait for Save. Applying a swap is itself an
  edit, so the button goes quiet behind the open sheet; the sheet stays.
- **The sheet** (`StrengthenSheet`): the cached report, or an offer that says
  what it is, takes the goal, and quotes the price from `estimates_usd`; then
  "Reading the deck… about a minute". Each swap is a row — the card out, the
  card in (both peek on hover, `CardPeek`), the reason, and **Apply**, which
  removes one copy of the card going out and adds the card coming in to the
  deck you have open. Nothing is saved until you press Save; the bracket and
  game-changer pill re-read the list when you do, the way any edit shows.
  Applied rows say "Applied". Warnings and the keep list follow.

## Tests

`tests/test_strengthen.py`: eight proposed swaps, one survives, and each
drop names its reason (wrong colours, above the bracket, invented card,
already in the deck, `out` not in the deck, not in the engine); a game
changer is fine once the target bracket allows it; a colourless commander
still rules out a coloured card; swaps are capped; the
pass calls the `draft` tier with the tool, leaves the deck untouched, caches,
and a second call is free while another goal, another bracket or one changed
card is another report; a cached gameplan reaches the prompt; one pass per
deck at a time; and over HTTP the 404 for someone else's deck, the plan gate
and the budget gate before any call (a pro account with no balance is a 402
quoting the $0.30, and the model is never asked), the estimator's bracket by
default, the cache, the ledger
row, a bad bracket, and a deck edit invalidating the report; and `latest_for` returning the
newest report about the list as it stands and nothing once a card changes.

## Known limits

- The model proposes cards from its own knowledge, not from a pool: the
  server can only refuse what it knows to be wrong (the six checks above).
  A legal, in-identity, implemented card that is simply a bad suggestion
  still shows — with its reason, for the player to judge.
- No price awareness (the index has no prices; Scryfall's price terms would
  have to be read first), no "accept all", no write-back to Moxfield.
- The player's game history with the deck is not an input yet: a deck that
  keeps losing the same way is better evidence than a decklist, and the
  reviews (`docs/game-review.md`) are where that evidence lives.
- The cost has not been measured against a real Opus call.
