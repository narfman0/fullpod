# The revealed top card of a library (Oracle of Mul Daya, Courser of Kruphix) reaches the browser and is never drawn

Report `854183d850` (matt, 2026-09-27, game `208104087c7d`, T41): "I have
an Oracle of Mul Daya on the battlefield, which says I should 'play with
the top card of your library revealed' but I can't see the top card of my
library anywhere". Expected: "I should be able to see the top card of my
library".

## What the capture shows

The `board.state` for the seat carries the card: beside `library_size:
40` the player entry has `top_card: {name: "Conduit of Worlds", id:
"p18", types, mana_cost, rules}`, with Oracle of Mul Daya on the
battlefield. The engine publishes `PlayerView.topCard` as `top_card`
(`pin/2026-09-18l`, `docs/engine-ui-surface.md`), the server passes the
player entry through (`seat_loop.board_data`), and LLM pilots already
read it as "top of library revealed: Forest [p12]" on the head line
(`docs/board-ui.md` "Revealed and looked-at piles").

## Cause (product, web only)

The client declares the field and nothing reads it: `top_card` occurs in
`web/src/types/board.ts:131` and nowhere else under `web/src`. The seat
tile (`web/src/Board.tsx` ~line 896) draws "N hand · M library · K gy"
and no card.

## Fix

Draw the revealed card on the seat tile next to the library count, for
every seat whose entry carries one (a Courser reveals to the table, so
opponents' entries carry it too): a small thumb or the name, tappable to
read (`openSheet`, the way `RevealTray` and log mentions do), text-only
mode included. It changes on every draw, so it rides `board.state` like
the rest of the tile. While there: with Oracle's "you may play lands from
the top of your library", check that a land on top is offered as a play in
the priority options and that the option resolves to the card sheet even
though the card is not on the board (`bridge_protocol.py` ~line 247).

Lane: product.

## Verify

Free practice with Oracle of Mul Daya or Courser of Kruphix: the tile
shows the top card, it changes after a draw, and the CPU's tile shows its
own when it has one. Then the reporter's replay
(`/#replay/208104087c7d?at=3754&pov=You`).
