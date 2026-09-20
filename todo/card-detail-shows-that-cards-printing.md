# Card detail shows *that card's* printing: the sheet and the hover peek render the default art, not the chosen one

Owner report (2026-09-20): the preferred printing does not always show up
in the card detail — in a game, hovering a card or opening its detail
shows a different printing than the card on the board. Whenever a card is
clicked (or hovered, or held), the detail must show that card's printing.

## What is wrong

The board and the detail resolve the image through two different paths:

- **Board, hand, stack, reveal tray, motion**: `useCardReader.imageFor(card,
  owner)` — your deck's chosen printings (`chosenArt`, from the seat deck's
  `mainboard` + `commanders` images) win over the card cache's default
  art, and token art applies its deck/personal choices (`docs/decks.md`
  "Printings", "Token art").
- **Detail**: `CardDetail` (`CardSheet.tsx`, shared by `CardSheet` and
  `CardPeek`) renders `info?.image ?? tokenImage(tokenArt)`, where `info`
  is `cards.get(card.name)` — the `/api/cards/by-name` record, i.e. the
  index's *default* printing. `GameView.tsx` passes exactly that to both
  the sheet and the peek; `Replay.tsx` does the same for its sheet. So a
  card whose deck line chose `(SET) NUM` lifts with the right art and
  reads with the wrong one. Tokens are fine (they go through `tokenArt`).

## Do

1. **One image lookup.** The sheet and the peek take their image from the
   same function as the board — `imageFor(card, owner)` with the card's
   owner (controller name, or `card.owner` for a stolen permanent — the
   same rule `Board.tsx` uses) — with `info.image` only as the last
   fallback. Simplest shape: `CardDetail` gets an optional `image` prop
   (or the whole `imageFor`), and `GameView` / `Replay` pass it.
   Every entry point counts: click/tap (sheet), mouse hover (peek), hold
   and right-click (sheet), a card mention in the log/prompt, an option's
   linked card, the stack item, the reveal tray, the library search.
   The replay's reader has the same seam (`Replay.tsx` `sheet`).
2. **Assert it.** A client test for `CardDetail` given a chosen printing
   (once `web-test-runner.md` lands; until then the harness page in
   `docs/board-ui.md`), and a note in `docs/board-ui.md` "The lifted card"
   / `docs/decks.md` "Printings": the detail shows the same printing the
   board does.

## Then (bigger, optional — decide before starting)

Today "that card's printing" is only *your* choice: an opponent's card
always shows the default art, because the client only reads your deck and
a `BoardCard` carries no printing (`docs/decks.md` limit, 2026-09-17). The
exact answer is for the seat to report each card's printing — XMage keeps
`expansionSetCode` / `cardNumber` on every card the `.dck` importer built
from a `[SET:NUM]` line — as `set` / `collector_number` on the board card,
and for the client to resolve the image from that (the index's
`printings` table already keys on it: `_fill_printing_images`). That makes
precons, golden decks and opponents' chosen printings all read right,
with no deck lookup in the client at all. It is an engine-surface change
(`docs/engine-ui-surface.md`, one at a time, own `engine/mage` clone) —
split it into its own file when it is picked up; steps 1–2 fix the
reported bug without it.
