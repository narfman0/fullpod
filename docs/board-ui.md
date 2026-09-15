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
(`#admin`) appear when auth is on (`soft-launch-auth.md`).

## Table layout

Your hand is a docked, horizontally scrolling row at the bottom with the
action bar above it. Opponents are compact seat tiles in a ring across the
top (1 = centre, 2 = side by side, 3 = left/top/right with the far seat
raised); each tile shows name, life, commander, hand/library/graveyard
counts and a miniature battlefield (capped at 12 thumbs with "+N"; cards
the pending decision refers to are always shown). Tap a seat to focus it:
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

## Known gaps

- Board updates arrive on the human's priority windows, not continuously.
- No animations / motion yet (attack animations toward the targeted seat
  are the obvious first one).
- Landscape phones put the ring on the top row; a true circle using the
  left/right edges would fit better.
- Activated abilities on a permanent ask "play land or activate?" as a
  button panel; a tap-menu on the card would be nicer.
