# Full Pod — TODO

## Deckbuilder: mana curve + bracket estimate
Add to the deckbuilder (`web/src/Deckbuilder.tsx`), Moxfield-style:

- **Mana curve** — histogram of nonland cards by CMC (0,1,2,3,4,5,6,7+).
  Data is already available: the card index stores `cmc` and `type_line`
  (skip cards whose type_line contains "Land"). Can compute client-side from
  the deckbuilder's `cardInfo` map, or server-side for consistency.

- **Commander bracket estimate (WotC brackets 1–5)** — primary signal is the
  count of Game Changers in the deck.
  - **Key find:** the Scryfall oracle data already has a `game_changer: true`
    boolean per card (verified: Rhystic Study → true, Sol Ring → false). So
    store that flag in the card index (`card_data.py`) instead of hardcoding
    the ~48-card list — it stays current with the user's `sync_cards.py`.
  - v1 heuristic (from the plan's bracket research): 0 GC → likely 1–2,
    1–3 GC → bracket 3 (Upgraded, max 3 GC), 4+ GC → bracket 4+. Refine later
    with mass-land-denial / extra-turn-chain / early-2-card-combo detection
    (Commander Spellbook data) per the official beta framework.
  - Suggested shape: a server module `brackets.py` (Game Changers count from
    the index flag + heuristics), surfaced in `validate()` and/or a
    `POST /api/decks/estimate` endpoint the builder calls (debounced) so the
    bracket + curve update live as you edit. Add unit tests.

## AI deck registry: generate decks by bracket (1–5)
Per the plan (AI decks = registry of decklist + cached gameplan), add a
generator that produces a legal 100-card Commander deck for a requested
bracket and archetype, and a way to pick bracket in the lobby.
- Bracket signal is the same as the deckbuilder estimate (see above): Game
  Changers count from the `game_changer` flag in the card index; 1–2 = none,
  3 = ≤3, 4–5 = unbounded + combos/fast mana/MLD. Enforce on output, don't
  just hope: validate the generated list with `validate()` + the bracket
  estimator and regenerate/repair if it misses.
- Generation: LLM (Haiku, per policy) drafts from a candidate pool the server
  pre-filters by color identity + bracket rules (EDHREC data is already in
  `~/workspace/mtg/edhrec` for commander staples); server fills lands/curve
  deterministically. Cache by (commander, bracket, version) in the registry
  next to the gameplan.
- Precons stay the bracket-2 baseline (`spike/mage-bench/data/decks/commander`).

## Give the AI a gameplan: pick the right cards, tutor for its engine
Today the pilot knows nothing about its deck: `xmage_game.py` only writes the
precon's one-line `strategy` into the event stream and launches the pilot
without `--system-prompt`, so Haiku sees the deck one castable card at a time.
The plan's registry design (decklist + generated, cached gameplan) is the fix:
- **Gameplan generation** (one-time per decklist hash, cached in the registry,
  versioned): from the decklist + oracle text, generate a compact plan —
  win conditions, the engine/key pieces and what enables them, mulligan
  guide (what a keepable hand needs), curve priorities by turn, what to
  tutor for and when (e.g. "Demonic Tutor → Sol Ring turn 1–2, else the
  missing combo half"), what to hold up / counter, and what NOT to do
  (don't fire the wrath while ahead). Bounded (~1–2k tokens) so it lives in
  the cached stable prefix.
- **Inject it**: pass the plan as the pilot's `--system-prompt` (or a
  `--gameplan` file appended to the default prompt) so it's in the prompt
  prefix and cached across the whole game. Same for precons — generate once
  and store next to `data/decks/commander/*.json`.
- **Tutor/search decisions**: these show up as "choose a card from library"
  choices with a long option list; the plan's "tutor targets" section is
  what makes them good. Check the invalid-action rate and choice quality on
  those specifically (log a `decision.tutor` tag from `bridge_protocol`).
- **Card-choice quality**: with the plan in place, also feed the pilot a
  short "cards in hand + why they matter" glossary from the plan (piece
  roles: ramp / engine / payoff / interaction) so it sequences correctly.
- Model policy still Haiku-only; the gameplan is where cheap models get most
  of their lift, so measure before/after on the same precon matchup (turns to
  first engine piece, tutor hit rate, game length).

## Interactive board: play cards directly, not via popups
Today every engine decision is a button list in the `.decision` panel. Make
the board itself the input surface, driven by the same `decision.requested`
options (engine still enumerates legality — the UI only picks among them):
- Cards in hand whose name matches a `pN` option get a "playable" glow and are
  tap/click-to-cast; lands in hand click-to-play. Highlighting derives from the
  option list, never from client-side rules.
- Targets/attackers/blockers: when the decision is a choice over permanents,
  highlight those permanents and let the user tap them; confirm with a small
  sticky bar ("Attack with 2 · Done"). Mana payment auto-resolves when the
  engine offers a single legal plan; otherwise fall back to the option list.
- Keep the current option panel as the fallback for anything unmapped
  (mulligan, starting player, modal choices) so nothing regresses.
- Needs card ids in `board.state` that match option ids from the bridge — check
  `bridge_protocol.options_for` and extend the option payload with the
  referenced card id/zone so the UI can join them without name-matching.
- Mobile: tap-to-select + a Done bar instead of drag; long-press for oracle text.

## AI not playing cards in the first turns — FOUND & FIXED (2026-09-14)
Root cause: the native Anthropic adapter placed `cache_control` inside
`tool_result.content` (on the inner text block) when the tail cache
breakpoint landed on a tool message; the API rejects that with a 400 on every
call, and the pilot's error path is "pass priority", so the AI passed all game.
Fix in `spike/patches/mage-bench.patch` (`anthropic_native.py`): the marker goes
on the `tool_result` block itself; regression test added. Verified in a real
game: 93 calls, 0 errors, AI plays a land every turn and casts from turn 3;
84/93 calls hit the prompt cache (18.4k of 18.9k tokens cached late game).
Follow-up worth doing: surface pilot `llm_error` events in the game log /
UI so a silently passing AI is visible instead of looking like bad play.

## Game lifecycle: abort / orphan processes
"Leave game" in the client doesn't stop the game: the observer, AI pilot and
both bridge JVMs keep running (and the pilot keeps making paid LLM calls)
until the server exits. Add `DELETE /api/games/{id}` (or abort on last
websocket disconnect after a grace period) that runs `XMageGame._cleanup`, and
have the lobby's Leave button call it. Also worth a startup sweep of stale
`ObserverMain`/`magebench.pilot`/`BridgeClient` processes from a crashed server.

## (backlog — from docs/phase1-shipped.md)
- Animations / motion polish on the board.
- Undo (needs the bridge rollback patch scoped in the integration notes).
- Board updates only on the human's priority — stream continuous updates.
- Fuller deck validation (banlist, singleton beyond basics).
- Warm-pool startup (#3): ~22s → single digits.
- 3–4 player pods; AI deck registry + generated gameplans.
