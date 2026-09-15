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

## Table layout: my hand docked at the bottom, opponents in a ring, focus modes
Today the board is a vertical list of player strips that flows with content.
Wanted (esp. for 3–4 player pods):
- **My hand is always at the bottom** — a fixed dock (horizontal scroll /
  fan on phone), independent of board scroll; the action bar sits just
  above it. My battlefield directly above the hand.
- **Opponents literally in a circle around me**: 1 opp = top; 2 = top-left /
  top-right; 3 = left / top / right. Each seat is a compact tile: name, life,
  hand/library counts, commander, and a *miniature* battlefield (tiny card
  thumbs or just counts + key permanents) so the whole table fits one screen.
- **Focus modes** (tap to enter, tap outside / back to leave):
  - tap a seat → that player's board fills the view at full card size (their
    battlefield, graveyard, exile, commander zone), the rest shrinks to a rail;
  - tap a card → the existing reader sheet (hold) or an inline zoom;
  - "whole table" → the ring overview above.
  Decisions still work inside any focus: glow/tap mapping is by card id, so a
  target on an opponent's board can be tapped either in the ring tile or in
  their focused view.
- Combat in the ring: attackers animate toward the targeted seat; incoming
  attackers shown on my edge. (Animations are a later phase; layout first.)
- Implementation: a `Table` layout component around the existing
  `PlayerStrip`/`BoardCardView` pieces; seat positions from the players
  array order relative to `is_you`; CSS grid areas per player count; focus =
  a `focus: {player?} | {card?} | null` state in GameView. Phone: ring on
  top ~45% of the screen, my board + hand below; landscape gets the true
  circle.

## Choose printings for your decks (Moxfield-style) and show them in play
Investigate letting the deckbuilder pick a specific printing per card (set /
collector number / art), persisted in the deck, and used for the card image
on the board — not just in the builder.
- Data: the card index is oracle-level (`oracle-cards.jsonl`, one row per
  card). Printings need Scryfall's `default-cards` bulk (all printings, with
  `set`, `collector_number`, `image_uris`, `frame_effects`, `promo`) — ~2GB
  JSON; index only (oracle_id, set, number, image_uris, released_at, finishes)
  into SQLite so a "printings of X" query is cheap. Or fetch printings lazily
  per card via `https://api.scryfall.com/cards/search?q=oracleid:...&unique=prints`
  and cache — cheaper to start with.
- Deck model: `DeckCard` gains optional `set` + `collector_number` (Moxfield's
  `.txt` export already carries `(SET) NUM` — parse and keep it on import).
- Builder UI: a "printings" picker on a deck line (grid of art thumbnails).
- In play: the bridge only knows card NAMES (and the engine's own set/number,
  which is whatever XMage resolved — see the loadDeck name fallback). Map
  board card name → the deck's chosen printing on the client (`cards` cache
  keyed by name; prefer the deck's printing image when the name matches a
  deck entry; opponents' cards keep the default printing). Tokens/copies
  have no printing — fall back to default.
- Legal posture unchanged: images stay Scryfall hotlinks at runtime.

## Card images: MDFC / split back faces 404
Seen in play: `/api/cards/by-name/Murkwater%20Pathway` → 404. The bridge
reports back faces / halves by their own name, but the oracle index is keyed
by the full "Front // Back" name. Index each face name (`card_faces[].name`)
as an alias → the parent card, and pick the matching face's `image_uris`
when the face is a back face (MDFC/transform/split).

## Interactive board — DONE (2026-09-14), follow-ups
Shipped: press-and-hold any card (hand or battlefield, yours or theirs) for a
reader sheet with full art + oracle/engine rules text + counters/tapped/sick
state; tap-to-cast / tap-to-play-land on glowing hand cards; attackers by
tapping creatures + "Attack with N" bar; blockers by tapping blocker then
attacker; targets by tapping permanents or the player strip; mana sources by
tapping. The engine still enumerates every legal option — the client only
maps `option.ref` (card id / player) onto what's on screen; anything it can't
map stays a button, so no legal choice is ever unreachable. Empty priority
windows ("play instants?" with nothing castable) are auto-passed server-side
(`is_empty_priority_window`) while still refreshing the board. "Leave game"
now aborts (`DELETE /api/games/{id}`) and kills the per-game processes.
- Blockers pairing UI is implemented but hasn't come up in a live game yet —
  verify the first time the AI attacks into open blockers.
- Priority stops: on your own turn with castable cards you still get asked at
  every step (upkeep/draw/each combat step/end). Add Arena-style stops
  (only ask at main phases + declare attackers/blockers + when the stack is
  non-empty, unless you toggle "full control") — pass-through the rest like
  empty windows.
- Ability picker: a land/permanent with an activated ability asks "play land
  or activate?" as a button panel; could be a tap-menu on the card.
- Mana payment: engine auto-taps by default; the mana `kind` only shows when
  the engine needs a colour choice. Fine for now.
- Hand cards get `playable` from the bridge every board update — could glow
  faintly even between decisions as a hint.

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

## Game lifecycle — abort DONE (2026-09-14); remaining
`DELETE /api/games/{id}` cancels the driver (kills observer/pilot/bridges),
the client's Leave button calls it, and app shutdown aborts all games. Also
fixed: each game's observer now logs in with a unique name (two concurrent
"spectator" logins kicked each other off the shared engine and the second
game never started). Remaining: abort on last websocket disconnect after a
grace period (closing the tab still orphans), and a startup sweep of stale
`ObserverMain`/`magebench.pilot`/`BridgeClient` processes from a crashed server.

## [low] Player name + AI named after its commander
- Let the player set a display name (lobby setting, persisted in
  `~/.fullpod/settings.json` or localStorage → sent with `POST /api/games`).
  XMage usernames stay per-game unique (`You-<gid>`); only the display label
  in `_display` / the event stream changes, so nothing engine-side moves.
- Name the AI seat after its commander: "Meren of Clan Nel Toth" instead of
  "Haiku Rival" (or "Meren (AI)"). The precon JSON knows its commander (first
  line of the list / `commanders` once the registry exists); today the deck
  name is used for the `seat.joined` event only. Also show the commander on
  the player strip.

## (backlog — from docs/phase1-shipped.md)
- Animations / motion polish on the board.
- Undo (needs the bridge rollback patch scoped in the integration notes).
- Board updates only on the human's priority — stream continuous updates.
- Fuller deck validation (banlist, singleton beyond basics).
- Warm-pool startup (#3): ~22s → single digits.
- 3–4 player pods; AI deck registry + generated gameplans.
