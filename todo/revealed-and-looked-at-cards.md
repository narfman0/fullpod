# Revealed cards, looked-at cards and a revealed library top reach the board (and "play from the top" stops reading as "activate")

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).
`GameView` and `PlayerView` carry three things the seat drops:

- **`PlayerView.topCard`** — the top card of a library that is public
  (`Player.isTopCardRevealed`: Courser of Kruphix, Oracle of Mul Daya,
  Vizier of the Menagerie, Bolas's Citadel). Without it the board shows
  nothing, and worse: `getPlayable` lists a playable top card (Courser's
  land drop) by id, `Views.findCardView` finds no view for it, and
  `DecisionRenderer.select` labels it `activate` from the "not in any
  zone the views render" branch (with a `LOG.warn`) — a Forest on top
  reads as "Forest (activate)". With `topCard` in the views the choice
  resolves like a hand card and gets `action: "land"`/`"cast"` with
  `from: "library"`.
- **`GameView.revealed`** — named piles of cards revealed to everyone
  (a tutor's find, "reveal your hand", Fact or Fiction's five). Today the
  log line names them (`LogText` links the name to the printed card),
  the cards themselves don't appear anywhere.
- **`GameView.lookedAt`** — cards *this seat* looked at without a choice
  (Sensei's Divining Top, "look at the top card", an opponent's hand via
  Peek). The Swing client keeps a window per name until the effect ends.
- `companion` — n/a until companions are legal at the table.

## What to build

`Views.players`: `top_card` (a `cardInfo` with `id`) on a player whose
top is revealed; `findCardView` and the `select` renderer treat it like a
hand card, so the choice is a real cast/land with `from: "library"`.
`DecisionRenderer.situation`: `revealed: [{name, cards}]` and
`looked_at: [{name, cards}]` when non-empty, cards as `cardInfo` + `id`.

Client: the top card drawn face-up on the library stack of the seat tile
(the card image; tap-to-play when it is lit, same as a hand card);
`revealed` and `looked_at` as a small tray above the log the way the
stack is shown — named, dismissed when the engine stops sending it.
Pilot: `render_situation` adds "Top of <name>'s library: X" and
"Revealed (<name>): …".

`Views` commit and pin; `BoardPlayer.top_card`, a `RevealTray`; a
scenario golden with Courser of Kruphix playing a land from the top
(`docs/engine.md` "A scenario golden") — the seat replay is what proves
the choice's `from` and short id.
