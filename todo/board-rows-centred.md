# Board: centre the rows of cards, not left-justify them

Every row of cards on a battlefield is `.card-row { display: flex;
flex-wrap: wrap }` (`board.css`, rendered by `Board.tsx`), so cards pile
up from the left and a board with three permanents sits in the left third
of its seat with empty felt to the right. A table has cards in the middle.
Default to `justify-content: center` — on your own board, the focused
board, and the `.card-row-mini` rows in the ring tiles — and keep the
zone labels where they are (a label above a centred row is fine; a
centred label reads as a heading).

Then look at what centring changes: a wrapped row's last line centres on
its own, which is what paper looks like; the hand dock stays a
left-anchored scrolling row (`.hand-row`, it overflows on purpose — don't
centre a row that scrolls, the first card would be unreachable when it
overflows); the ring tiles' "+N" overflow marker sits at the end of a
centred row, check it still reads. Phone width and card size 3, as
always, and the replay view shares the CSS. `docs/board-ui.md` "Table
layout" gets the sentence.

If it wants to be a preference later it joins `settings.ts`
(`todo/tap-angle-setting.md` adds one the same way); this task is the
default only.
