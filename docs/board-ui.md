# Client: lobby, board, history — design (as built, 2026-09-15)

Everything user-visible is derived from the append-only event stream
(`board.state`, decisions, engine messages, `game.created`,
`game.finished`); the client never holds mutable board state of its own.
That is what makes undo, replay and the log the same data. Code:
`web/src/Lobby.tsx`, `NewGame.tsx`, `GameView.tsx`, `Board.tsx`,
`Replay.tsx`, `ManaText.tsx`.

## Lobby

Tabs (URL hash `#play|#decks|#ai|#history` wins, then `localStorage`
`fullpod.lobbyTab`; back button follows the hash):

- **Play** — your name (sent as `player_name`), the usage/budget pill,
  ▶ New game / Quick game / Free practice, and **Recent games** from
  `GET /api/games?limit=` (`history.py` summarises each `events.jsonl`:
  seats, decks, turns, result/winner, live/aborted/interrupted; cached per
  file mtime).
- **Your decks** — deck grid (Play / Edit / Delete), + New deck, Paste a
  decklist; cards show commander, count, colour pips, bracket estimate.
- **AI opponents** — the generate box, generated decks grouped by bracket
  (delete, "vs it"), and the precons list with filter ("vs it" / "Play it").
- **History** — every game with result, turns, duration, $ from the ledger
  by `game_id`, Delete (`DELETE /api/games/{id}/history`), Replay.

The New game wizard is a sheet reachable from any tab; the deckbuilder is
its own screen. A Login screen, account bar and the owner Admin page
(`#admin`) (`soft-launch-auth.md`).

## Table layout

Your hand is a docked, horizontally scrolling row at the bottom with the
action bar above it. Opponents are compact seat tiles in a ring across the
top (1 = centre, 2 = side by side, 3 = left/top/right with the far seat
raised); each tile shows name, life, commander, hand/library/graveyard
counts, a miniature battlefield (capped at 12 thumbs with "+N"; cards
the pending decision refers to are always shown) and graveyard/exile piles
at its right edge (see "Closed zones"). Tap a seat to focus it:
that board at full size with graveyard/exile, other seats in a rail, "←
Table" back. Your own board focuses the same way. Decisions work in every
view (glow/tap by card id; player targets on the seat head). Verified
with 3 opponents at 1440 px.

**Card scale**: `--card-scale` on `.game` (default 2 on ≥761 px, 1 on
phones; slider 0.75–3 in the game header, remembered as
`fullpod.cardScale`) scales hand, own board, focused board and ring minis.

## Interactive board

Press-and-hold any card for a reader sheet (full art, oracle/engine rules
text, counters/tapped/summoning-sick state). Tap-to-cast / tap-to-play-land
on glowing hand cards; attackers by tapping creatures + "Attack with N";
blockers by tapping blocker then attacker (only legal pairings light up);
targets by tapping permanents or the player strip; mana sources by
tapping. The engine still enumerates every legal option — the client only
maps `option.ref` (card id / player) onto what's on screen; anything it
can't map stays a button, so no legal choice is ever unreachable. Header:
Smart stops toggle, card-size slider, ↶ Undo, connection badge, Leave.

Text-only mode: every card image has a text fallback, so the board works
with images blocked (legal posture: no bundled art, Scryfall hotlinks).

## Mana glyphs

`<ManaText>` swaps `{…}` tokens for Scryfall symbol SVGs
(`https://svgs.scryfall.io/card-symbols/<SYM>.svg`; `{W/U}`→WU, `{2/W}`→2W,
`{B/P}`→BP), 1 em inline, text fallback on image error. Used in the reader
sheet, deckbuilder search results, decision panel and action bar, and the
game log. Same runtime-hotlink posture as card art.

## History and replay

`Replay.tsx` opens a finished game: the board at each snapshot, scrub /
turn jump / play at 0.5–4×, decisions asked and answered for every seat,
and the log in sync; data from `GET /api/games/{id}/events` (memory while
live, disk after). A point-of-view selector shows any seat that recorded
boards (host or guests). Pure client work over the stream — no engine.
Shareable replay links and seed-based resume are open (`save-resume.md`).

## Board legibility (2026-09-15)

Born from a false bug report ("Cut Down only lets me pick my own creature"
— the target had stolen-creature hexproof the UI never showed). The bridge
now exposes on every battlefield permanent: `owner` (only when someone else
controls it), `attached_to` / `attachments` (stable short ids), and `uid`
(first 3 chars of the engine UUID — the ref engine log lines embed as
"Name [58c]"). The client renders badges on cards (`Board.tsx` `.badges`):
⇄ stolen (title says the owner), 🔗n attachments / ↷ attached-to (titles
name them), and short chips (HEX, FLY…) for keywords granted after
printing — derived in `keywords.ts` from the delta between current `rules`
and printed oracle text, gated on the engine's `modified` flag. The card
sheet shows the full story (Granted / Attached / Owned-by lines) and
already carried current rules. "Gains control" log lines get an
`ev-control` highlight. Creature-target prompts append "Not targetable —
Name: hexproof/shroud/protection" for obvious exclusions (client-derived;
the engine's possibleTargets carries no reasons).

## Log lines link to cards (2026-09-15)

`LogText.tsx`: engine log messages name cards as `Name [58c]`; those spans
become tap targets that open the card sheet, preferring the live board
permanent with the matching `uid` (current rules, granted abilities) and
falling back to printed data by name. The `[58c]` is stripped from the
visible text. Name boundaries aren't guessable (names contain commas), so
the span before a ref is validated suffix-longest-first against the
exact-name card lookup — grounded, never fuzzy; misses are cached.
Hovering a mention glows the matching board card (`CardMarks.highlight`).
Used by the live log and the replay log.

## Battlefield rows by type (2026-09-16)

"Creatures on top, artifacts and enchantments in the middle, lands at the
bottom — how a real board is arranged." The bridge sent no types (it used
`isCreature()` internally for P/T and only `is_land` for hand cards); fork
commit `199890d6` puts `types` — the engine's *current* `CardType` names —
on every battlefield permanent and hand card, so an animated land or an
Opalescence'd enchantment lands where the rules say, not where the printed
type does. `layoutBattlefield` (`Board.tsx`) splits a board into
creatures / other nonland permanents (artifacts, enchantments,
planeswalkers, battles) / lands, first matching row wins (an artifact
creature is a creature), empty rows collapse; order within a row is the
bridge's name-stable sort so nothing shuffles under a tap. Opponent boards
in the focus view are mirrored (their lands nearest them), as paper boards
face each other. Ring tiles stay one line but in row order — creatures
first, lands last (what the "+N" cuts). Attachments are tucked behind
their host (`.host-group`) with the top strip peeking out and still their
own tap target, only when the host is on the same battlefield. Cards with
no `types` (replays recorded before this) fall into the middle row, so an
old replay is one flat row, as before.

## Decision options link to cards (2026-09-16)

Born from "being asked to pick a card gives a list of names and nothing
else". An option only becomes a tappable board card when its `ref.card` is
visible; everything else (library search, graveyard/exile picks,
reveal-and-choose, hidden zones) was a plain label. `_choice_ref` now
carries the card's exact `name` (`OptionRef.name`; abilities are named
after their source card by the bridge), and `OptionButton` renders that
prefix of the label as a `NameLink`: tap the name → card sheet (the live
permanent when `ref.card` is on the board, else the printed card by name),
tap the rest of the button → answer. The click is stopped at the link so
reading never answers. `NamedText` (`LogText.tsx`) links exact, known
names in free text — the prompt body ("Your hand: …", "Incoming
attackers: …"), the not-targetable hint, and decision lines in the live
log and the replay (`LogText names=`). Names come from the server (option
refs, incoming attackers, the board) and are matched longest-first —
never guessed from the text.

## The stack (2026-09-15)

`bridge_protocol.decision_meta` passes structured stack items through
(`_stack_item`: id, name, source_card, ability_text, owner, targets) —
recorded on `decision.requested`, so replays and undo see the same thing;
the bridge builds them top-of-stack-first and keeps ids in action results
(fork commit). `StackView.tsx` renders a sticky panel in the game area:
top item highlighted, thumbnail, controller, ability blurb, "→ targets";
tap to inspect (live board card preferred). With a non-empty stack the
priority bar says "<top> (<owner>) will resolve — respond or pass". Old
games recorded bare name lists; the client renders those name-only.

## Closed zones: graveyard and exile (2026-09-16)

Graveyard and exile were only reachable by focusing a seat, so in practice
nobody found them. They are now permanent fixtures on every seat: a pair of
piles (`ZonePile`) parked at the right of that player's battlefield, which
is where the XMage client keeps them relative to a player. Both the ring
tiles and your own board carry them (`.seat-body` is a flex row: battlefield
grows, `.zone-strip` is fixed at the right); the focused-seat view keeps its
full rows, which is what "up close" means.

A pile shows the **count**, a GY/EX label, and the first card's art dimmed
behind it. It keeps its place when empty (dimmed, not clickable) so the zone
has a fixed home rather than appearing and vanishing. Art only — never the
text fallback: a card name behind the number is illegible at 38×52, and
text-only mode has to stay usable.

Tapping opens `ZoneViewer`, a sheet over the board with every card at hand
size, reusing `CardRow` — so tap-to-answer and hold-to-read (`CardSheet`)
work exactly as they do on the battlefield. Answering a decision from inside
the viewer closes it; holding to read does not, so the sheet stacks and you
come back to the list. Escape and the backdrop close it.

The state lives in `Table`, keyed by **seat name** rather than the player
object (the board is replaced wholesale on every update), so replay and
spectator views get the zones for free — both render the same `Table`.

**Decision-aware.** A pending decision can target a card in a closed zone
(reanimate, flashback, escape). If any card in a zone is in
`marks.actionable`, the pile glows and carries a dot — otherwise the only
clue is a bare name in the button row.

**Opponents' zones are readable too**, deliberately: reading an opponent's
graveyard is normal Commander decision-making, and the bridge already sends
every seat's zones.

Limits, both engine-side (`BridgeGameStateBuilder`):

- **There is no "top of the graveyard".** The bridge sorts graveyard and
  exile by card name, not zone order, so the viewer says "sorted by name"
  and the pile art is explicitly decorative. Cards that care about graveyard
  order can't be reasoned about from this UI (nor from the LLM's board
  state, which reads the same data).
- **Exile is one flat pile per player.** XMage groups exile into named
  windows ("exiled by X", face-down vs revealed); the bridge flattens that,
  so a Bojuka Bog exile and an adventure card sit in the same list. Hidden
  information is still safe — names come from `CardView.getDisplayName()`,
  which the engine builds per-player, and `face_down` already renders as
  "Face down" in the card sheet.

## Counters (2026-09-16)

Two different things are called counters and they arrive in different
places, which is why Meren's experience was invisible: counters *on a
permanent* (+1/+1, charge, stun) ride on `BoardCard.counters`, counters *on
a player* (experience, poison, energy) on `BoardPlayer.counters`. The bridge
had always sent both (`player.getCounters()`); the client had no field for
the player half and parsed it away. `counters.ts` now owns the presentation
rules for both so the three render sites can't drift.

- **Player counters sit next to life in the seat header**, on every seat —
  an opponent's experience and poison are public and you play against them.
  Short labels (XP, ☠, ⚡) with the full name in the title; tone by meaning
  (poison red, experience green, unknown counters neutral gold).
- **The card badge shows the largest stack, not the sum.** Three +1/+1 and
  two -1/-1 is not "5": the badge shows `3` tinted by that counter's tone
  with a `+` when other types are present, and the title carries the full
  breakdown.
- **The sheet lists counters as chips, per type** ("+1/+1 ×3", "stun ×1").
  They used to render through `.sheet-flags`, whose colour is `var(--bad)`,
  so counters read as a warning alongside "Tapped / Face down".
- **A commander's sheet echoes its controller's experience**, labelled "a
  player counter, not on the card" — derived by finding whose battlefield
  the permanent is on and matching the name against that seat's commanders,
  never stored on the card.
- **The rules block says which text it is showing**: "Current rules",
  "Current rules (modified)" or "Printed text". Permanents and cards in
  hand/graveyard/exile all carry `rules` from the engine and the sheet
  already preferred them over printed oracle text — it just never said so,
  which is the whole point for a card with counters and granted abilities.

Not sent by the bridge, so not shown: **commander damage** (per-player,
per-commander) — the obvious sibling and a fork change when it matters.

## Known gaps

- Board updates arrive on the human's priority windows, not continuously.
- No animations / motion yet (attack animations toward the targeted seat
  are the obvious first one).
- Landscape phones put the ring on the top row; a true circle using the
  left/right edges would fit better.
- Activated abilities on a permanent ask "play land or activate?" as a
  button panel; a tap-menu on the card would be nicer.
- Control changes highlight the log line but don't toast.
- Stack items don't yet glow their targets on the board, and resolution
  isn't animated.
- Tapping a board card doesn't scroll the log to its last mention.
- Commander damage isn't sent by the bridge, so it isn't shown anywhere.
- Closed zones come from the bridge sorted by name, so graveyard order is
  unavailable, and exile is flat rather than grouped into XMage's named
  exile windows. Both are fork-side changes if they ever matter.
- `engine.message` could be pre-split server-side into `{text, refs}` so
  replays/headless clients and the LLM prompt agree on what a mention is,
  instead of the client regexing `Name [id]`.
