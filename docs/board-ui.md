# Client: lobby, board, history — design (as built, 2026-09-15)

Everything user-visible is derived from the append-only event stream
(`board.state`, decisions, engine messages, `game.created`,
`game.finished`); the client never holds mutable board state of its own.
That is what makes undo, replay and the log the same data. Code:
`web/src/Lobby.tsx`, `NewGame.tsx`, `GameView.tsx` with its pieces in
`web/src/game/` (`docs/server-layout.md` "Client"), `Board.tsx`,
`Replay.tsx`, `ManaText.tsx`.

## Lobby

Tabs (URL hash `#play|#decks|#history|#people|#spectate` wins, then
`localStorage` `fullpod.lobbyTab`; back button follows the hash. `#ai` —
the AI opponents tab Decks absorbed — lands on `#decks`, and so does a
saved `ai`; `web/src/Lobby.test.tsx` holds the mapping):

- **Play** — your name (sent as `player_name`), the usage/budget pill,
  ▶ New game / Quick game, and **Recent games** from
  `GET /api/games?limit=` (the `games` index's rows, each the summary
  `history.py` makes of a game's `events.jsonl`: seats, decks, turns,
  result/winner, live/aborted/interrupted; `production.md` step 4).
- **Decks** — every deck you can play, in one panel (2026-09-19, owner
  ask): **Your decks**, the grid (Play / Edit / Sync) with commander,
  count, colour pips and bracket estimate, with + New deck / Import a deck
  / Sync all in its heading row; then **Curated decks** grouped by bracket
  and **Preconstructed decks** with its filter. A deck that isn't yours has one
  gesture — tapping the row opens it read-only in the deckbuilder, where
  Clone and Play are (`docs/decks.md` "Opening a deck read-only"). Playing
  *against* a deck is the wizard's Opponents step, which lists both kinds,
  so no row carries a "vs it". A load that failed says so (2026-09-20):
  the tab's three lists catch as one, and a rejection puts "Couldn't load
  your decks — reload the page." above the grid and holds back the "No
  decks yet" line — an expired session or a restarting server used to be
  reported as an empty shelf. Importing from the paste box opens the
  editor as soon as the save returns, and only then refreshes the lists
  un-awaited: a refresh that trips can no longer read as a failed import
  and invite a second Import press into a duplicate deck. The editor
  opens with a one-line flash in its header — "Imported · 100 cards", or
  "Imported · check 2 warnings" when validation had something to say —
  which clears itself after six seconds (`Deckbuilder.tsx` `flash`).
  The tab speaks the lobby's visual vocabulary (2026-09-20): a link is
  the accent (`a` in `app.css`) — the browser's default blue was
  unreadable on the warm dark palette; the ★ that marks a commander is
  `.cmd-star`, the accent, in every listing including the wizard's
  pickers; a deck name composes as flex with its colour pips, wrapping,
  the way every other deck row already did; the two secondaries beside
  + New deck are `ghost`, as Play's are. Your decks are cards in a grid
  and every deck that isn't yours is a `.deck-row` — one class for
  opponent decks and precons, which were the same rule written twice —
  at one type scale with the cards; the card/row split stays the
  ownership signal. `.decks-title` owns its vertical rhythm instead of
  leaving it to the h2 default, and a bracket heading sits a level below
  it, under a hairline.
  The tab reads top-down as "play, then make" (2026-09-20). The authoring
  buttons were a toolbar above the first heading, so the page's only
  top-level primary was + New deck while every deck card below already
  carried Play as its own — two primary tiers on one screen, and a page
  that opened by asking a returning player to build something. They now
  sit right-aligned in the `Your decks` heading row (`.decks-head`) as
  ghosts, + New deck turning primary only at zero decks, and the paste box
  opens *under* that heading rather than above the heading its result
  lands beneath. "Paste a decklist" is **Import a deck**; one hint sits
  above the textarea, where it can be read before the paste, and names the
  shape — one card per line, commander last after a blank line, which is
  what a Moxfield `Export → .txt` already writes. Commander-last is the one
  rule a plain list breaks silently (`parse_decklist` takes the trailing
  block as the commander, so a list with the commander first validates with
  the wrong one). A pasted Moxfield *link* is answered with what to paste
  instead, since nothing fetches it (`decks.md` "The Moxfield link"); the
  box stays open with the text still in it. The empty state names the free
  paths — + New deck, Import, or any preconstructed deck below, playable
  as it comes and clonable from the view it opens in — since the tab badge
  hides at zero and nothing else said there was content below the fold.
  **Curated decks** was "Opponent decks", which was wrong in both halves:
  a row opens a deck you can clone or take your own seat with, and a
  preconstructed deck is just as much an opponent in the wizard. It
  renders only when the registry has a deck, so one golden deck no longer
  puts a near-empty section between your decks and the shelf a newcomer
  can play from at once. **Preconstructed decks** was "Precons", jargon
  over 143 rows with no sentence of its own; it has one now, and each row
  carries its `strategy` as a second meta line rather than a hover-only
  `title`. Every section heading counts what is under it, and every
  mention of a bracket carries the same explanation: `brackets.ts` holds
  `BRACKETS` (written out twice before, in the lobby and the wizard) and
  `BRACKET_TITLE`, the hover. A group reads "Bracket 3 · Upgraded — 4
  decks" and a row that disagrees with its group says "estimated bracket 4
  by today's rules" instead of "est. bracket 4".
  The tab works without a mouse (2026-09-20). Every deck that isn't yours
  opens from a real `<button className="row …">` that fills its row:
  `button.row` (`app.css`) is the chrome reset — the row already draws the
  box, so the button draws none of its own and the pixels are unchanged —
  and it replaced a `div` with an `onClick`, which Tab skipped entirely
  and a screen reader read as plain text. The same reset turns the Play
  tab's "you are at this table" row and the owner's alert strip into
  buttons; it deliberately sets no `display` and no `margin`, because
  `button.row` out-specifies a row's own single-class rule and those two
  belong to the layout. A read-only row ends in a framed chevron (the
  `open` glyph), inside the tap surface: it is the only visible sign that
  the row opens, since the `title` that said so never shows on a phone.
  A colour pip carries its letter and the strip is one `role="img"` named
  "Colors: W U" — colour alone was the whole message, and R/G and B/W are
  a red/green and a grey/cream pair. Deck name, the paste box and the
  precon filter carry `aria-label`s (the filter is a `type="search"`, so
  a phone offers a clear button and the right keyboard), and what arrives
  late announces itself: an import or table error is `role="alert"`, and
  a sync's result sits in a `.deck-sync` box that is always in the DOM,
  empty and `aria-live` — a live region added at the same moment as its
  text is announced by nothing. Known limits: the card's Play/Edit strip
  is centred at the owner's ask where every other action strip in the
  lobby is left- or right-aligned; on a phone the buttons grow to fill the
  row but the Edit glyph does not (`button:not(.glyph)`), so a pencil
  stays a square rather than a half-width box; the owner's alert strip is
  40px tall on a phone (every button's floor) with its pills centred in
  it, where it used to be pill-height; and Sync all still scatters its
  results across the grid with nothing near the button summarising the
  run, and stale per-card diffs look like fresh ones (left open as the
  owner's call, [#9](https://github.com/narfman0/fullpod/issues/9)).
- **History** — every game with result, turns, duration, $ from the ledger
  by `game_id`, Delete (`DELETE /api/games/{id}/history`), Replay. Paged,
  searched and filtered since 2026-09-20 (before: the newest 100 and
  nothing said so): a search box (deck names, seat labels, format, result,
  id), result chips (won / lost / finished / left / paused / live), a
  format and a "with <person>" select (their choices come from the rows
  on screen, plus whatever the link asked for), from/to dates, and for
  the owner an "everyone's" chip in the same row (was a checkbox). Forty
  rows a page, **More** appends the next (`GET /api/games` with `cursor`,
  `api.md`); the heading counts what is shown, with a `+` while there is
  more. The filters live in the hash — `#history?q=…&result=won` — so a
  filtered view is a link and Back undoes a chip (typing replaces the
  entry rather than pushing one); `Lobby.tsx` `HistoryFilter`,
  `hashFor`, `splitHash`. The Play tab's recent eight and the People tab
  keep the plain call.

The New game wizard is a sheet reachable from any tab; the deckbuilder is
its own screen. A Login screen, account bar and the owner Admin page
(`#admin`) (`soft-launch-auth.md`).

### Loading, empty, failed (2026-10-15, #85)

Every list the client fetches has three states, and each one shows
something different:

- **Unloaded** is `null`. The state starts `null` and the first response
  sets it (`useState<DeckSummary[] | null>(null)`), so an empty array is
  always the server's answer, never the default. While a list is `null`
  the place its rows will take shows `Loading` (`web/src/Loading.tsx`: a
  small spinner and the word, `role="status"`), and a heading that counts
  the list shows no count ("Preconstructed decks", not "· 0").
- **Empty** is a loaded `[]`, and only then does the empty-state copy
  render: "No decks yet…", "No games yet…", "Nothing yet.", "Nothing
  open…", "Nobody outside the list…". The line is a claim about the
  account, so it waits for the account's answer.
- **Failed** is its own flag, unchanged: the Decks tab's
  `deckLoadFailed` puts "Couldn't load your decks" above the grid and
  holds back both the loading line and the empty line.

Before this, every list started as `[]` and the empty line was keyed on
`length === 0`, so for the first second on a cold box or a slow phone the
Decks tab told a player with twenty decks that they had none (and made
+ New deck the primary button on that claim), Play said "No games yet",
History "Nothing yet.", the seat picker "Precons · 0", the wizard's
bracket buttons "No reviewed deck at bracket N on this server yet", and
Admin's lists "None". Where it applies: `Lobby.tsx` (decks, curated
decks, precons, games on Play and History), `DeckList.tsx` (the wizard's
and the pod table's seat picker; either list `null` is one loading
line), `NewGame.tsx` (the bracket buttons' title says "Loading the
reviewed decks…" while they are disabled for that reason; the precon
picker), `PodTable.tsx`, `Health.tsx` (problem reports), `Admin.tsx`
(people, pending links). The deckbuilder's
card find is the same rule in miniature: "No card matches." renders only
once the search for the current text came back (`searching` in
`Deckbuilder.tsx`), not in the gap while it is out or while the field is
ahead of the debounce. Lists that already waited on `null` — Account's
reviews and reports, People's following, Spectate, the table itself —
were the pattern. A test per changed list asserts the loading state
before the mocked fetch resolves and the empty copy after it resolves
empty (`Lobby.test.tsx`, `DeckList.test.tsx`, `NewGame.test.tsx`,
`Admin.test.tsx`, `Deckbuilder.test.tsx`).

## Glyphs (2026-09-20)

The secondary actions every screen repeats were words — "Copy link",
"Report", "Hide", "Account", "Settings", "Sign out", "Send an idea",
"Edit" — and on a phone the History row's action strip wrapped to two
lines of them. They are glyphs now, and the audit is one file:
`web/src/glyphs.tsx` is the map (one drawing per meaning, used everywhere
that meaning appears) and `GlyphButton` the button; `web/src/share.tsx`
is the one "copy this link" (`ShareButton`, `shareLink`, `copyText`,
`useCopy`) that History, People, Spectate, the game header, the replay
and the table screen all use — there were three copies of the clipboard
call and its prompt fallback before.

The rules, so it doesn't turn into a puzzle:

- **A glyph keeps its words** as `title` and `aria-label`; the copied
  feedback stays visible text (the share glyph flips to a ✓ for a
  moment, `aria-live`).
- **One glyph per meaning everywhere**: share is the box with the arrow
  out of its top (not a chain link) wherever a link is copied; report is
  a flag; hide is an eye struck through, unhide the eye open; account a
  person; settings a cog; sign out an arrow leaving a door; an idea a
  bulb; edit a pencil; open a chevron pointing right.
- **Primary actions stay words**: Watch, Rejoin, Resume, Replay, Review,
  Play, New game, Play/Pause, Pause, Leave, Concede, Invite, Import,
  Admin (rare, owner-only), Keys, Smart stops / Full control (a state, not
  an action). "Back to lobby" is `← Lobby`, as the replay already had it.
- **Inline SVG on `currentColor` at 1em** rather than Unicode: the share
  glyph has no Unicode form that renders alike on Fedora, Android and
  iOS, and a cog or an eye comes up as a colour emoji on some of them.
  Generic UI shapes only — no mark of anyone's (plan §07).
- Keyboard shortcuts (`shortcuts.tsx`) are unaffected.

Where each one is: History / People / Spectate rows (share, hide/unhide,
report; the delete × and the `follow` link as before), the lobby's
account bar (account, settings, idea, sign out), the game header (report,
share, settings), the replay header (share — new: there was no way to
pass a replay on from inside it; shown for a public game with a turn
played, on a `#share/` view too, since a viewer passing the link on is
the point), the table screen (share), the Decks grid (edit, framed like
the buttons beside it) and the Decks tab's read-only rows (open, framed
the same way — decorative there, since the row's own button is named).

## Table layout

Your hand is a docked row at the bottom, fanned to fit its width ("A big
hand fans" below), with the action bar above it. Opponents are compact
seat tiles in a ring across the top (1 = centre, 2 = side by side, 3 =
left/top/right with the far seat raised), **in turn order clockwise from you** (2026-09-18, engine
`pin/2026-09-18p`): the seat that plays next is on your left, the one
that plays right before you on your right, from the board's
`turn_order` (0 = you). The engine's turn cycle runs opposite to seating
order — XMage's player list inserts at the front, so seated P1, P2, AI1,
AI2 the turns go P1, AI2, AI1, P2 — and the old alphabetical order
agreed with it only by luck of the usernames at a one-human table. The
"Pass until *X*'s end step" menu names the highest `turn_order`, and the
server's hold reads the same field (`XMageGame.prev_seat_user`), so the
two can't disagree; each tile shows name, life, commander, hand/library/graveyard
counts, a miniature battlefield (two lines of thumbs, "+N" for the rest;
cards the pending decision refers to are always shown) and graveyard/exile
piles at its right edge (see "Closed zones"). Tap a seat to focus it:
that board at full size with graveyard/exile, other seats in a rail, "←
Table" back. Your own board focuses the same way. Decisions work in every
view (glow/tap by card id; player targets on the seat head). Verified
with 3 opponents at 1440 px.

**Peek** (2026-09-18, report `94e936c39e`: "hot keys to temporarily
expand an opponent's board … auto-hides when released"): the same focus
view, momentary. `Focus` carries `peek: "key" | "hold"` — how it opened
decides what closes it, and nothing else about the view changes. Hold an
arrow key (`←` `↑` `→` the seat in that ring position, `↓` your own; the
"Keyboard" table) and its release is "← Table"; a tap of the arrow
(< 250 ms) is a tap of the tile. A press-and-hold on a seat's **head**
(name / life strip; `useLongPress`, the card convention — on a mouse as
on touch, and not while the seat is a target) peeks, and the pointer
coming up, anywhere, closes it: the tile it started on is gone by then.
The head has no right-click peek: its pointerup would close it at once
on most desktops.

A seat has no hover peek (a card still does). One shipped with the
arrows — a mouse resting on an opponent's head for 350 ms opened their
board, and the pointer leaving the focus view closed it — and was removed
on report `2c69f4224e` ("Hovering over my opponent's name focuses the view on
their battlefield … it should only focus their battlefield if I click
their name"). It was the only one of the three that fired without the
player doing anything deliberate, and a pointer on its way across the
ring pauses on a name often enough to swap the whole table by accident.
The rule since: the table changes when you tap or hold, never because
the mouse stopped. The arrows and `Shift+[1–9]` remain the hands-free
momentary look `94e936c39e` asked for.

**Shift+[1–9] peeks by seat number** (2026-09-19, the rest of report
`94e936c39e`, which asked for digits). It sits beside the arrows rather
than instead of them: an arrow points at where a tile *is*, which is the
quicker gesture at a three-seat ring, and a digit names *which* seat,
which is the only one that still works when the ring grows past what
three arrows can point at. `Shift+N` is the Nth opponent tile, left to
right — `Board.ringOrder`, the same order the ring lays its tiles out in
and the same the arrows read, so a seat's number never disagrees with its
position. Read off `code` (`seatForDigit`), because the shifted key is
`"!"` and not `"1"`, which also keeps it clear of the bare digits that
answer a button panel and of the hand fan's own arrows. It is a held
reveal only: a two-key chord is never an accidental tap, so releasing
always comes back to the table (the arrows keep their tap-to-focus), and
a seat already up close is left alone — a momentary reveal has nothing
to add to it, and its release must not close what a tap opened.

**Ring tiles are one size** (2026-09-17, owner: "make opponents board
state consistent size"). The ring's grid rows stretch their tiles to the
tallest (`align-items: stretch`; the `ring-3` far seat keeps its raise),
and a tile's mini battlefield is a fixed two lines of thumbs
(`MINI_LINES` in `Board.tsx`; `.seat-mini`'s `min-height` in `board.css`
is two lines whether the board is empty or full, a line being the thumb's
face — `--mini-w` / `--mini-h` on `.game` — or its turned box at 45°),
so a seat never grows because someone played more lands and never jumps
when the first permanent lands. How many thumbs fit is measured, not a
constant: `useMiniLimit` reads the row's width (a ResizeObserver) and
one rendered thumb's face after each render and packs the row the way
flex-wrap does (`miniFit`: greedy lines, turned cards as wide as the tap
setting makes them, the "+N" reserved on the last line), re-rendering
only when the cap changes — so it follows card scale and every
breakpoint. Decision cards move to the front of the cut row, so they
stay visible past the cap. Checked at 390 (three across, two across),
844 × 390 and 1440 px with 1–3 opponents, scale 1–3, all three tap
settings.

**Landscape phones** (`(max-height: 520px) and (min-width: 560px)`,
2026-09-17): opponents take the left and right edges instead of a top
row so my board keeps its height — a three-column grid with two rows
per edge (seat 1 top-left, 2 top-right, 3 bottom-left, 4 bottom-right;
my board spans both rows and, with one opponent, the right edge too), so
two seats on one edge sit one above the other. Everything that is "phone
chrome" — the collapsed log, the compact header, the phone card faces,
the tighter table and seat padding — is keyed on *narrow or short*
(`(max-width: 760px), (max-height: 520px)`), and the short-screen rule
trims the header, action bar (buttons beside the text, not a row of
their own) and hand dock (no "Your hand" label) further: 390 px tall has
none to spare. Checked at 844 × 390 (1 and 3 opponents) and 568 × 320.

**A big hand fans** (2026-09-19). Seven cards fit the dock; twelve spilled
off the right edge and the only way to see the rest was a thin scrollbar
or a drag — and the cards out of view were exactly the ones you forgot
you had. On a landscape phone the row overflowed at five. Now the cards
overlap to fit, the way a paper player fans a big hand: while `n` cards
fit at the old 8 px spacing nothing changes, and past that each card
slides under the next, never past a **24 px sliver** — enough to read
the mana cost and the first word of the name on the covered edge. Every
card is on screen; nothing scrolls.

It is one CSS declaration, no JS layout pass: a flex item's percentage
margin resolves against the flex container's content box, so the whole
formula is the neighbour's `margin-left`
(`clamp(24px − cw, (100% − n·cw) / (n − 1), 8px)`; `gap` can't go
negative). `n` and `n − 1` come in as `--n` / `--gaps` from the render —
counted in *slots*, so a pile is one of them and so is the "−" that
folds one back — and the hand's face size is `--hand-cw` on the row (it
was on the card), so one number decides both the card and the fan. A
container query round the row was the first attempt and is not usable:
Firefox resolves `100cqi` against the viewport for a declaration that
lays the container's own contents out, which made the fan ~20 px too
wide at every width.

The re-spacing is animated, because `.bcard` transitions `margin` over
0.12s: change `n` — draw a card, expand a pile by six — and the fan
slides to its new spacing rather than jumping. Worth knowing when you
screenshot it: a shot taken inside that window catches the cards that
survived the render still at the *old* spacing while the fresh ones are
already at the new, which looks exactly like a layout that failed to
re-resolve. It isn't one — in headless Firefox a row rewritten from 6
slots to 13 lands pixel-identically on a fresh render of 13 — and
`display: none` and back appears to "fix" it only because that is what
cancels a running transition.

**The lifted card.** Hover, keyboard focus, `selected`, or a touch scrub
raises one card 4 px and gives it `z-index` so it reads whole; the
neighbours don't move. A card the decision speaks about (actionable,
mana source, highlighted, attacking) also sits above an *inert* neighbour,
so a card with nothing to say never clips its glow ring. Two actionable
cards side by side (every land in a main phase) share that `z-index` and
DOM order decides: the left one's right edge stays covered, three edges
of the ring showing, which reads well enough not to spend a per-card
`z-index` on.

**On touch** there is no hover and a phone never peeks, so the tap
meaning is decided per *hand state*, never per card:

- *Hand fits (no overlap)* — exactly as before: tap acts, hold reads.
- *Hand overlapped* — a **scrub** lifts. Touch the fan and slide; whichever
  card is under the finger raises, and on release it stays raised. The
  whole strip is the target, not the 24 px sliver, and the row no longer
  scrolls, so the drag is free (`useLongPress` gives up on both tap and
  hold past 10 px of movement, so a scrub answers nothing and reads
  nothing). A tap on a covered card is a zero-length scrub: it lifts it.
  A tap on the *lifted* card acts, a hold on it reads, and a tap anywhere
  else in the dock drops it — a covered card can't be cast blind. A
  mouse is exempt (`pointerType`), because hover already lifted the card
  under the pointer.
- *Floor* — at the 24 px sliver, 568 px holds ~22 cards; past that the row
  overflows and scrolls again, the old behaviour as the fallback rather
  than the default.

**Identical cards pile in hand too** (2026-09-19). Five Forests are one
slot with a `×5`: `bucketPiles` and `PileView`, the same components and
the same rendered-state rule as "Battlefield stacking" below, so a pile
in hand is never a lie about what is under it either. It is the one
treatment that shrinks the *count* rather than the card, so it composes
with the fan — a twelve-card hand with seven Forests is six slots, and
six slots don't overlap where twelve did.

Three tap meanings could have collided (lift, act, expand). They don't,
because the fan's rule is the outer one and the pile's the inner one, so
a tap still means exactly one thing, decided per hand state:

| tapping a… | hand fits | hand overlapped |
| --- | --- | --- |
| card, or live pile | acts | lifts it; a tap on the lifted one acts |
| idle pile | expands in place | lifts it; a tap on the lifted one expands |
| "−" | collapses | lifts it; a tap on the lifted one collapses |

A hold reads the card behind any of them, lifted or not, as before.

**Expand in place**, inside a fan already at its floor, means the row
grows by the pile's members plus one "−" slot and `--n` follows: the fan
tightens (sliding, over the 0.12s above), and at the 24 px floor it
scrolls — exactly what a hand of that many loose cards does. Piling only
ever *lowers* the slot count, so expanding can at worst put the row back
where an unpiled hand would have been, plus the "−". That "−" takes a
whole card rather than the small chip a battlefield row uses: the fan's
formula assumes every slot is one card wide, and a chip would open a gap
in the middle of it. Expansion is local `useState` in `HandDock`, keyed as
`CardRow` keys it — a pile's key changes the moment its members stop
matching, so there is nothing worth persisting past that.

The lift is an index into **slots**, not cards, so `←` / `→` walk a pile
as one thing and `Enter` is the lifted slot's own meaning (act, expand
or collapse — whatever its tap would have done). Being a position and
not an identity, it drops whenever the slot list changes under it — a
card drawn, a pile expanded or folded back — rather than pointing at
whatever moved into that position. The count pip sits
bottom-left, which is the corner a fan leaves uncovered, so `×7` reads
without lifting anything; it is a size smaller in the dock than on the
battlefield so it fits the sliver. **Motion**: a pile carries no
`data-id`, so a card leaving one for the stack falls back to the dock's
`zone:hand:<player>` anchor — the battlefield's answer to the same gap.

Known limit: the scrub has only been driven with synthetic pointer events.
The cards keep `touch-action: pan-x pan-y`, so a real browser is free to
claim a sideways drag as a pan and send `pointercancel` — there is nothing
to pan in the fitting case, but if one does, the scrub degrades to "a tap
lifts". Pinning `.hand-row .bcard { touch-action: pan-y }` would settle it
at the cost of the floor's sideways scroll, which is the one thing down
there that *is* a pan; worth a minute on a phone against `fullpod-dev`
before spending that.

`HandDock` reads the fan off the DOM (`getBoundingClientRect` of the
row's children) when a gesture starts rather than recomputing the CSS,
so `board.css` stays the only thing that decides the layout, and mirrors
the lift in a ref as well as state because two taps inside one frame must
not both see the old lift. **Keyboard**: with the dock *tabbed to*,
`←` / `→` move the lift along the fan and `Enter` acts; the dock stops
those keys reaching the window, so they don't also peek at a seat
("Keyboard" below). Tabbed to, because clicking a card focuses the row
as well, and a fan that answered the arrows on any focus would end the
seat peek at the first click of the game — silently, since
`:focus-visible` doesn't match a mouse. So the row remembers whether a
pointer was down when focus arrived and only a tabbed-to row takes the
arrows; a mouse lifts the card it hovers anyway. Motion needs nothing:
`captureRects` measures the rendered box, so a card flying hand → stack
already starts from its overlapped position. Checked headless at 1280
with 7 / 8 / 12 / 13 / 20 cards, 844 × 390 and 568 × 320 with 5 / 12 /
22 / 28, and `--hand-scale` at 0.5 and 3; and with twelve cards of which
seven are Forests — piled, expanded, live and idle — at 1280, 844 × 390
and 568 × 320, checking that a tap on a covered card sends nothing and a
tap on a live pile in a hand that fits sends one card. The fan's own
spacing was measured off the pixels at 1280 / 620 / 568 with 6 / 7 / 8 /
13 / 20 / 28 slots, one of them the "−": the pitch is even across the
whole row, holds at the 24 px floor, and a row rewritten from 6 slots to
13 settles pixel-identically on a fresh 13.

**The label opens the hand** as a sheet: "Your hand · 12 ⤢" is a button
that opens `ZoneViewer` on the hand, like the graveyard and exile piles
("Closed zones"), for when you want every card at full size over the
board. The short-screen rule still hides the label, so that escape hatch
is desktop and portrait only; the fan is the answer there.

Every row of cards (`.card-row`: battlefield rows, ring minis, the zone
sheet) centres its cards, the way cards sit in the middle of a table,
and centres them vertically so a turned card keeps its centre; a wrapped
row's last line centres on its own. The hand is the one row that doesn't:
it fans from the left, and centring it would move every card whenever one
was played.

**Card scale**: the settings sheet's overall slider (0.75–3; default 2 on
a screen at least 761 px wide *and* 521 px tall, else 1 — a landscape
phone is wide but not tall, and at 2× my board overflowed its column
there) is `--base-scale` on `.game` / `.replay`, and one multiplier each
for the hand, my battlefield (and the focus view) and the opponents' ring
tiles (0.5–2, default 1; owner ask 2026-09-17: "everything should have a
distinct multiplier local to this client") are `--hand-scale` /
`--board-scale` / `--ring-scale` beside it. Each area (`.hand-dock`,
`.my-board` + `.focus-board`, `.ring .seat`) multiplies its own into
`--card-scale`, which is what every face rule reads; every `.bcard`
carries its face size as `--cw` / `--ch` (per size and breakpoint, times
the scale); the image fills it and the turned-card margins are computed
from it, so there is one place a card's size is decided. The ring tile's
fixed lines follow `--ring-scale` (taller tiles, not more cut thumbs).
The zone piles and command slot beside a board are fixed sizes and don't
scale with any of it.

## Interactive board

Press-and-hold any card (or right-click it) for a reader sheet (full art,
oracle/engine rules text, counters/tapped/summoning-sick state); with a
mouse, hovering shows the same detail beside the card ("One control per
button" below). Tap-to-cast / tap-to-play-land
on glowing hand cards; attackers by tapping creatures + "Attack with N";
blockers by tapping blocker then attacker (only legal pairings light up —
"Blocking: only the blocks the rules allow");
targets by tapping permanents or the player strip; mana sources by
tapping. The engine still enumerates every legal option — the client only
maps `option.ref` (card id / player) onto what's on screen; anything it
can't map stays a button, so no legal choice is ever unreachable. Header:
Smart stops toggle, card-size slider, ↶ Undo, connection badge, Pause,
Leave (back to the lobby, seat kept — Rejoin from History), Concede (a
confirm, then `POST …/concede`; hidden for watchers and once you are out),
Report. A seat knocked out at a table that plays on (`seat.out`) sees
"You're out of this game — watching it to the end" where its decisions were.

Text-only mode: every card image has a text fallback, so the board works
with images blocked (legal posture: no bundled art, Scryfall hotlinks).

A card's image and printed text come from one lookup by name
(`/api/cards/by-name`, `useCardReader`), asked for once per name: a lookup
on its way is shared by every board and log mention that wants it, and its
answer is kept whichever board asked. Joining a game replays the whole
record, hundreds of boards in a few seconds; while each board asked again
for every unanswered name, a rejoin sent two to three thousand lookups and
the browser refused the overflow (`net::ERR_INSUFFICIENT_RESOURCES`). Only
a 404 is remembered as "not a card"; any other failure leaves the name to
be asked for again when the board next changes (before 2026-12-18 every
failure was remembered, so a refused lookup left a real card as text until
the page was reloaded). Known limit: a failed lookup is not retried on a
timer, so on a board that never changes again the card stays text.

## Mana glyphs

`<ManaText>` swaps `{…}` tokens for Scryfall symbol SVGs
(`https://svgs.scryfall.io/card-symbols/<SYM>.svg`; `{W/U}`→WU, `{2/W}`→2W,
`{B/P}`→BP), 1 em inline, text fallback on image error. Used in the reader
sheet, deckbuilder search results, decision panel and action bar, and the
game log. Same runtime-hotlink posture as card art.

## History and replay

`Replay.tsx` opens a game: the board at each snapshot, scrub /
turn jump / play at 0.5–4×, decisions asked and answered for every seat,
and the log in sync; data from `GET /api/games/{id}/events` (memory while
live, disk after). A point-of-view selector shows any seat that recorded
boards (host or guests). Pure client work over the stream — no engine.
A running game is the same viewer with a growing tail — live at the edge,
scrubbable back — reached from the Spectate tab (`spectate.md`); share
links are `share-replays.md`; seed-based resume is `save-resume.md`.

## Game over (2026-10-01)

When `game.finished` arrives the board puts a popup in the middle of the
screen, over the table at every width (`game/GameOver.tsx`, styles in
`board.css`). The final board stays behind it. Before this the end was one
line of text under the table, easy to miss on a busy board and easier to
miss on a phone.

- **The headline is the outcome from the viewer's seat**
  (`gameOverFrom`, `game/outcome.ts`): "You won" when
  `game.finished.winner` belongs to your seat, "<label> won" otherwise,
  and "Draw", "Game over" or the reason when no winner is named. The
  winner's label is looked up as a seat id (`seat_labels`) and compared
  with the viewer's seat (when the record has no entry, with the board's
  `is_you` name). `result` is never parsed. A host-side "You lost" with no
  winner reads "<host> lost" to anyone but the host. Under the headline
  is the number of rounds.
- **The actions**: Play again, View board, Replay, Review and Lobby.
  Review is the paid game review (`game-review.md`) and opens as its sheet
  over the board. It is offered under the same gate as History's Review
  (LLM features on for the account, a finished game that wasn't aborted,
  at least one turn, a seated player) and shows the review's estimate
  (`credits.md`). Replay is offered when there was at least one turn.
  When an abort ends the game, the headline is the reason and the actions
  are Play again, Replay and Lobby. A spectator sees "<label> won" with
  Replay and Lobby.
- **Play again** opens the new-game wizard on its opponents step, filled
  with the same table. If this tab started the game, that is the exact
  setup the wizard sent (`sessionStorage` `fullpod.setup`, kept the same
  way the deck the board was opened with is kept). Otherwise the setup is
  read back from the record (`rematchFrom`): each seat's deck as its
  `seat.joined` names it — one of your decks (`deck_id`), a registry deck
  (`ai_deck_id`) or a precon (`precon_id`) — with each AI seat's pilot (CPU
  or LLM), and the game's visibility and rules. A seat the server dealt at
  random says so (`random`) and is dealt at random again, not given the
  precon it happened to get; a record from before seats carried
  `precon_id` names no precon, so its precon seats come back random too.
- **Closing it**: ×, Escape, a tap on the backdrop and View board all
  close it. The strip under the table stays as one compact line: the
  headline, ← Lobby, and "Show result", which reopens the popup. Once
  closed, the popup does not come back by itself for that game in that
  tab, even after a reload. The game ids are kept in `sessionStorage`
  (`fullpod.gameOverSeen`) and never in the stream.
- It follows the `motion` setting: a short fade and rise, or none when
  motion is off. It has no images, so text-only mode is unchanged.

## Board legibility (2026-09-15)

Born from a false bug report ("Cut Down only lets me pick my own creature"
— the target had stolen-creature hexproof the UI never showed). The engine's
board (`Views`) exposes on every battlefield permanent: `owner` (only when someone else
controls it), `attached_to` / `attachments` (stable short ids), and `uid`
(first 3 chars of the engine UUID — the ref engine log lines embed as
"Name [58c]"). The client renders badges on cards (`Board.tsx` `.badges`):
⇄ stolen (title says the owner), 🔗n attachments / ↷ attached-to (titles
name them), and short chips (HEX, FLY…) for keywords granted after
printing — derived in `keywords.ts` from the delta between current `rules`
and printed oracle text, gated on the engine's `modified` flag — on an
opponent's creature too since `pin/2026-10-06` (#79): the flag used to
compare with the view's `original`, which XMage builds only for what the
viewer controls, and now compares anyone else's face-up permanent with
its card read from the game (never a face-down one). The card
sheet shows the full story (Granted / Attached / Owned-by lines) and
already carried current rules. "Gains control" log lines get an
`ev-control` highlight. Creature-target prompts append "Not targetable —
Name: hexproof/shroud/protection" for obvious exclusions (client-derived;
the engine's possibleTargets carries no reasons).

### A refused target says why (#94)

Report `76ced52941`: Treason of Isengard offered Lidless Gaze in the
graveyard, the player picked it three times, and three times the same
prompt came back without a word. Ground Seal was out. XMage offers a
target by the spell's filter and applies "can't be the target" effects
only when the target is chosen, so a card under Ground Seal — or a
player behind Leyline of Sanctity — is offered, refused and asked
again; the engine's reason was a public log line that came sometimes
before the re-asked prompt and sometimes after. The engine was right;
the prompt was mute. The annotation above cannot cover it: it is
derived in the client, for creatures.

The re-asked question carries the reason itself: `note` on the result
directly after the refused pick (the engine half,
`docs/engine-fork.md`), which `decision_meta` passes to the request
as it always passed the mana prompt's. Matching the re-ask to the log
line in `seat_loop` was the first idea and is not done: the line is not
reliably there.

- **The panel says it as the refusal it is** (`Refusal`,
  `DecisionPanel.tsx`): "**That target was refused —** Ground Seal:
  Cards in graveyards can't be the targets of spells or abilities.", in
  the error colour with a rule down its left, on its own row above the
  prompt, `role="status"` and remounted per question so a second
  refusal is announced like the first. Every `target` — a graveyard
  card, a player, a spell on the stack, a permanent — is the on-board
  `ActionBar` (`useDecision` `ON_BOARD`), where the row sits outside
  `.action-text`: that text is capped at three lines so a long prompt
  cannot eat the table, and on a phone the reason alone is three lines.
  `ButtonPanel` draws the same row for a `note` on any question it is
  given (without the "target" words unless it is one); it drew no note
  before.
- **A mana prompt's note is advice, not a refusal**, and reads as it
  did: muted, trailing the "Pay …" line ("Once Convoke is used, only
  sources that just tap can pay the rest…").
- **A pilot is told the same** (`pilot.render_question`): "(your last
  pick was refused — … Pick something else, or decline if you can.)" in
  the question, so a model does not pick the refused target until its
  tries run out.

Known limits: the refused card is still offered, and still glows as a
target — leaving it out means running each candidate through the
engine's check, which logs as a side effect. The look was checked by
screenshot at 1100 px and 390 px; no test pins the layout (jsdom
computes none). On a phone the mana prompt's own note is cut by the
three-line cap, as before.

## Permanent state: damage, phasing, whose aura, curses, the announced X (2026-09-18)

`PermanentView` carries these and the seat dropped them
(`docs/engine-ui-surface.md`); `pin/2026-09-18k` puts them on the board:

- **`damage`** — damage marked on a creature this turn, a red `−n` pip by
  the P/T (the difference between "my 4/4 survives the next block" and
  not) and a line in the sheet.
- **`phased_out`** — the card stays in its row, ghosted and greyed
  (`.phased`), badged PHASED; it is not a control (the engine never
  offers it) and the sheet says when it comes back.
- **`controller`** on an attachment whose controller isn't its host's —
  the engine draws an aura on the *host's* controller's battlefield
  (`PlayerView.showInBattlefield`), so an opponent's Pacifism sits in
  your host group; it now wears the ⇄ badge with "<name>'s — attached to
  your permanent". **`attached_to_player`** for a curse: ↷ with the
  player's name, on its controller's battlefield where the engine keeps
  it.
- **`x`** — the X announced for a spell, from the engine's own
  `OTHER_COST_X` card icon: "Blaze (X=5)" in the stack view and an X=n
  badge on a permanent that was cast with one. Zero is left out (the
  icon reads 0 while X is still being announced).
- **`face_down_kind`** — morph / manifest / disguise / cloak beside
  `face_down` (disguise and cloak are face-down with ward); the sheet
  names it. Since #83 a face-down card in any other zone carries it too,
  with `printed_name` on the controller's ("Face-down cards" below).

`pileSignature` folds damage, phasing, X and the attachment's controller
in, so a damaged Bear peels off the pile of undamaged ones. The pilots
get all of it in the card's flags ("Dreadmaw 6/6 [p9, 2 damage marked]",
"Blaze (X=2)" on the stack line).

## Printed power and toughness (2026-09-26)

Two reports in one week (`237c17a7e3`, `d8e85f3b6f`) were a rules-correct
number read as a bug: a Seeker of Skybreak with a +1/+1 counter showing
1/2 under an opponent's Gravitational Shift, myriad tokens at the printed
2/1 beside an original Octavia had set to 8/8. The board had nothing to
say those numbers weren't printed — `modified` compares the rules text
alone, so a P/T-only change carried no signal.

The engine sends the printed pair on every creature now (`base_power` /
`base_toughness`, `pin/2026-09-26b`): a token's as created (what token
art was already keyed by, `pin/2026-09-19b`), a card's from the card in
the game (`game.getCard`) — not from the view's `original`, which XMage
builds only for the permanents the viewer controls, and an opponent's
pumped creature is the number a player asks about most. That card is the
wrong answer when the permanent is no longer that card, so the pair is
left out on a copy (a Clone as Bears would say 0/0), a mutated or
face-down permanent (a morph's hidden face) and anything no longer
wearing the card's name (a transformed or flipped card's front); no
signal beats a wrong one. `PrintedPowerTest` in the seat harness holds
the copy, the manifest and the opponent's creature, `TokenBasePowerTest`
a card and a token under an anthem.

`pt.ts` reads the pair against the current one: the `.pt` badge on a
board card is coloured green when nothing went down, red when nothing went
up, accent for a mixed change or a pair that isn't a number (a printed
"*"), and underlined in every case for a reader who can't tell the colours
apart; its title is "Printed 2/1". The card sheet says the same under the
current number. A Seeker under Gravitational Shift reads 1/2 in red with
"Printed 2/1"; a plain 2/1 reads as before. What changed it is not
listed — the sheet's counters, attachments and current rules, and the
opponents' boards, are where a player looks next; naming the effects and
their sources (the engine's layered effects) is a later step, only if
the printed pair turns out not to be enough.

## Revealed and looked-at cards, and a public library top (2026-09-18)

Three things `GameView`/`PlayerView` carry that the seat dropped
(`docs/engine-ui-surface.md`), on the board since `pin/2026-09-18l`:

- **`top_card`** on a player whose library top is public (Courser of
  Kruphix, Oracle of Mul Daya, Bolas's Citadel): the card with its id.
  The seat's `findCardView` knows it, so a play from the top is a real
  `land` / `cast` choice `from: "library"` — before, it fell into the
  "not in any view" branch and read "Forest (activate)". The option's
  label says "from library" (the commander's says "from command" the
  same way). On the table it is a chip on the seat head beside the
  library count (`TopCardChip`, Board.tsx; since 2026-09-28, report
  `854183d850` — the field reached the browser for ten days and nothing
  drew it): "top · Conduit of Worlds" with the art as a thumb when there
  is one and the name always, so text-only mode reads the same. It is on
  every seat that carries one — a Courser reveals to the table, so an
  opponent's tile shows theirs — and changes with every draw, riding
  `board.state` like the rest of the head. A tap reads the card (the
  same sheet a log mention opens); the chip is not a control, so the
  play from the top stays a button in the decision panel, and holding
  that button opens the live card by id (`useCardReader.playerCards`
  counts the top card). Making the chip the control, the way a hand
  card is tap-to-play and hold-to-read, is a later step, only if the
  button turns out not to be enough.
- **`revealed`** — the engine's named piles public to everyone (a
  tutor's find, a revealed hand, Fact or Fiction's five, a ninjutsu
  reveal), and **`looked_at`** — what this seat looked at (Sensei's
  Divining Top, a scry, a "look at the top five"). Both ride on
  `board.state` beside the board (`seat_loop.board_data`; a pile
  appearing or leaving with an unchanged board is a change), and
  `RevealTray` draws them as a strip of named thumbs above the table,
  looked-at piles dashed; a tap reads the card. A revealed pile lasts as
  long as the engine keeps it.

**A look is the looking seat's to read, in the tray and in its log**
(#93, report `82579e0390`: Kinnan's "look at the top five" found nothing
to put onto the battlefield, so the engine asked nothing, and the player
saw a spent {7} and five "puts a card on the bottom" lines). Two halves:

- *The pile stays.* XMage clears its looked-at piles at every priority
  window, so a look that came with no question was gone before the seat's
  next result. The seat keeps its own copy: a pile is on every result the
  engine builds for the looking seat until that seat's next answer that is
  not a pass the driver gave for it, and several looks before a window
  are several piles, oldest first (the engine half, `docs/engine-fork.md`).
  The tray needs nothing more: it draws the newest `board.state`'s piles,
  so a pile on consecutive boards is one pile, a board the stream skips
  as unchanged (`EventStream.append_board` counts the piles) leaves it
  up, and the first board without it takes it down.
- *The log says it, once.* `seat_loop.say_looks` appends "You look at:
  Island, Sol Ring, Forest (Kinnan, Bonder Prodigy)" — the cards in the
  pile's order, then the pile's name, which is the engine's title for the
  look and names its source. A pile has no id of its own, so a look is
  identified by where it is: a pile with the same name and the same card
  ids in the same order as one on the seat's previous result is the same
  look still showing; anything else is a new look. They are counted, so
  two identical looks before one window are two lines; and the seat's own
  accepted answer ends every look it had (`XMageGame.answer`, mirroring
  the engine), so the same cards looked at again straight after an
  answer are said again. A look that comes with a choice (a scry, the
  Top's reorder) gets the line too: the log answers "what did I look at".

The line names cards in a library, so it is private for real: the event
carries `private: true`, `games.redact` drops it for every other seat
and every spectator on the socket and the REST reads (as it drops the
loop banner — an ordinary seat-scoped `engine.message` is *not*
private), the client's log leaves another seat's out as a second lock
(`logLine`), a review written for another seat leaves it out
(`review.build_transcript`), and the replay's log shows it from the
looking seat's view only. A finished record is read whole, hands and
looks alike (`docs/share-replays.md`).

Known limits: a pile the engine still sends after an answer it accepted
is said a second time — the engine before the seat's own copy does this
for a look whose choice is several questions (ordering three cards), so
until that pin lands such a look can read twice. A resume starts with
nothing said, so a pile still showing when a game was parked is said
again.

The pilots get "top of library revealed: Forest [p12]" on the player's
head line and "Revealed (Worldly Tutor): Bear" lines in the situation.

## Face-down cards (2026-10-06, #83)

Report `9b8ac7e537`: "I have a card exiled face down with Foretell and
the card text is not visible to me if I click on the card." XMage names a
face-down card `"<Kind>: <name>"` for its controller (and for everyone
once the game is over) and `"<Kind>"` for anyone else
(`CardUtil.getCardNameForGUI`); the kinds are a fixed set
(`TokenRepository.XMAGE_IMAGE_NAME_FACE_DOWN_*`): Face Down, Manifest,
Cloak, Morph, Disguise, Foretell. Outside the battlefield and the stack a
face-down card comes with no text at all, so the foretold card reached
the board as `"Foretell: Delayed Blast Fireball"` and the sheet's lookup
by that name found nothing.

- **The board says what it is** (`face_down.annotate`, in `emit_board`
  beside `board_text`). In every zone and pile, a name that is a kind,
  `": "`, and a name the card index resolves (`CardIndex.get`, so a split
  card's full name counts) gets `face_down`, `face_down_kind` and
  `printed_name`; a bare kind that is no card's name gets the first two.
  `face_down_kind` is the kind in lower case — `foretell`, `morph`,
  `manifest`, `cloak`, `disguise`, `face down` — the strings the bridge
  already sends on a face-down permanent, which keeps its own and only
  gains `printed_name`. Both conditions are needed: "Circle of Protection:
  Red" has a colon and is a card. `name` stays as the engine sent it,
  because options and log lines name the card that way.
- **The reader shows the printed card.** The sheet and the hover peek,
  live and in the replay, look a card up by `printed_name ?? name`
  (`faceDown.printedName`), title it with the printed name, and show the
  printed text and image; the note under the stats says how it is face
  down — "Foretold — only you can see this" ("only its controller could
  see this" in a replay, which shows every seat once the game is over). A
  face-down permanent's own rules (a morph's 2/2 with no abilities) stay
  as current rules, with the printed text below as "Printed text (face
  up)". The board tile keeps the engine's name and its image lookup, so
  a foretold card still reads as face down on the table; text-only mode
  shows the same names. The rest of a library search counts a face-down
  card of yours by its `printed_name` (`restOfDeck`).
- **Nobody else gets the name** (`face_down.hide`, in
  `board_delta.redact_board` / `redact_delta` and `games.redact`). Each
  human seat's board is its own engine view, so a face-down card named on
  it is one that seat controls; for every other viewer of a running game
  — a spectator, another seat, the socket, `/events`, `/board?at=`, a
  mid-stream `board.sync` — its `name` becomes the bare kind and
  `printed_name` and `original_card` (the bridge's real name for the
  controller's morph) go. That was a leak before #83: exile is public, so
  a spectator of the foretelling seat read "Foretell: Delayed Blast
  Fireball", and the battlefield's "Morph: …" and `original_card` the
  same way. The prefix alone decides it there, with or without the card
  index. A delta's card change hides a face-down name the same way
  (`hide_change`), so a spectator's fold is the hidden board at every
  seq. The known limit: a change to `original_card` alone on a card
  already face down would pass; the bridge takes it from the card
  underneath, which never changes while the card stays face down.
- **A card you may look at is named for you, wherever it lies** (#102,
  `engine-fork.md` "The seat: face-down cards it may look at"). The
  engine names a face-down card for its owner; the seat also names one
  it holds a look permission for — Arvinox's take from each opponent's
  library sits in that opponent's exile as "Face Down: <name>" on its
  controller's board, lit when castable, and the cast option carries the
  same name. Annotation keys on the name, not on whose zone it is in, so
  it gets `printed_name` like a foretold card; every other viewer gets
  the bare kind, as above. The owner's own board still names it (the
  engine's rule), which the rules would not.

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
bottom — how a real board is arranged." The board carries `types` — the
engine's *current* `CardType` names — on every battlefield permanent and
hand card, so an animated land or an
Opalescence'd enchantment lands where the rules say, not where the printed
type does. `layoutBattlefield` (`Board.tsx`) splits a board into
creatures / other nonland permanents (artifacts, enchantments,
planeswalkers, battles) / lands, first matching row wins (an artifact
creature is a creature), empty rows collapse; order within a row is the
engine's name-stable sort so nothing shuffles under a tap. Opponent boards
in the focus view are mirrored (their lands nearest them), as paper boards
face each other. Ring tiles stay one line but in row order — creatures
first, lands last (what the "+N" cuts). Attachments are tucked behind
their host (`.host-group`) with the top strip peeking out and still their
own tap target, only when the host is on the same battlefield. Cards with
no `types` (replays recorded before this) fall into the middle row, so an
old replay is one flat row, as before.

## Battlefield stacking (2026-09-18)

Owner: "the board state gets big, so e.g. having 10 elemental tokens on the
board untapped is very noisy when instead it could be 10 stacked cards with
a clear UX. same for basic lands." `layoutBattlefield`'s rows ("Battlefield
rows by type" above) now go one step further within a row: permanents that
would render pixel-identically collapse into one card plus a count, the way
a physical table stacks its tokens and basics.

**The rule is rendered-state equality, not a card-type special case.**
`pileSignature` (`Board.tsx`) is a permanent's whole visible state — name,
tapped, `token`, `summoning_sick`, `modified`, `face_down`, owner, power,
toughness, loyalty, counters, current `rules` — or `null` for a card that
can never stack (an attachment, or a host wearing one; `.host-group`
already groups those and stays untouched). This one rule happens to cover
"ten Elemental tokens" and "six Forests" without ever checking `types` for
"Basic" or checking `token`.

**A pile is decision-aware without any decision-specific code.**
`markSignature` folds in every `CardMarks` flag (`actionable`, `mana`,
`selected`, `attacking`, `blocks`, `highlight`) a card carries, and
`bucketPiles` groups on `pileSignature` *and* `markSignature` together — so
a permanent the pending decision marks differently from its otherwise-
identical neighbours (three of ten legal blockers, one already `selected`)
falls into its own bucket on its own; nothing decides that explicitly.
Verified in the harness: marking 3 of 10 identical Forests `actionable`
produces a glowing pile of 3 and a separate idle pile of the other 7, not
ten loose cards — each still-uniform subset keeps piling.

**Exactly one tap meaning at a time**, so it's never ambiguous:
`PileView`'s `live = actionable || manaSource` (the same gate
`BoardCardView` uses). Live, the pile glows like any actionable card and a
tap **acts** — sends the first member's id through `handlers.onTap`, same
as a single card's tap, and that member peels off the pile as its own
state changes (a repeated tap on an all-legal-attackers pile reads like
tapping a stack of paper creatures one at a time to declare each). A
mana-source pile is live but never glows, matching "Tap your own mana
first" below — offered, never advertised. Idle (no live member), the pile
doesn't glow and a tap only expands it in place into ordinary
`BoardCardView`s — full fidelity, nothing sent anywhere — with a small
"−" chip to collapse it back; hold reads the representative card's sheet
either way. The count pip (`.pile-n`) is the one badge that is twice the
size of the others and ringed in the accent, and the one badge that does
not turn with a tapped card: it counter-rotates by `--tap` about its own
centre, so it sits on the turned card's corner and still reads as a
number (owner, 2026-09-18: "not very big and hard to see, and it rotates
when the cards rotate, which is no good"). Expansion is local `useState` inside `CardRow`, not a
setting: a pile's key changes the moment its members stop matching, so
there's nothing worth persisting past that.

Scope: `Battlefield`'s two call sites (your own board, the focused
single-seat view) via `CardRow`'s `group` prop — opponents get it for free
since they share the same component. The hand does it too, building its
own slots from the same `bucketPiles` because the dock is not a
`CardRow` ("A big hand fans" above). The ring tile's mini battlefield
keeps its own "+N" cut-row decluttering rather than piling (a separate,
unbatched render path); folding piles in there is open.
**Known gap**: a permanent joining a pile has no motion of its own (no
single `data-id` to fly to — the existing zone-level fallback covers a
permanent *leaving* the battlefield from inside a pile, same as other
un-animated transitions in this file).

## Decision options link to cards (2026-09-16)

Born from "being asked to pick a card gives a list of names and nothing
else". An option only becomes a tappable board card when its `ref.card` is
visible; everything else (library search, graveyard/exile picks,
reveal-and-choose, hidden zones) was a plain label. `_choice_ref` now
carries the card's exact `name` (`OptionRef.name`; abilities are named
after their source card by the renderer), and `OptionButton` knows which
card is behind it (the live permanent when `ref.card` is on the board,
else the printed card by name). It first rendered the name as a link
inside the button — tap the name to read, the rest to answer — which was
two controls in one hit target; superseded 2026-09-17 by "One control per
button" below. `NamedText` (`LogText.tsx`) links exact, known
names in free text — the prompt body ("Your hand: …", "Incoming
attackers: …"), the not-targetable hint, and decision lines in the live
log and the replay (`LogText names=`). Names come from the server (option
refs, incoming attackers, the board) and are matched longest-first —
never guessed from the text.

**Long lists scroll (2026-09-16).** A library search offers every card as
an option — 60+ buttons. The game grid is `100dvh` with `overflow: hidden`
(the log and table scroll, the page never does), so an unbounded option
row simply grew off the bottom of a phone and the cards past the fold were
unreachable; the choice could not be made. `.decision-options` and
`.action-buttons` now cap at 45/40dvh and scroll on their own
(`overscroll-behavior: contain`, so the swipe never bounces the page);
the prompt text and the hand dock stay where they are.

## Several activations on one card: the tap-menu (2026-09-19)

A card's tap answers with the option that names it — which only works
while a card carries one option. A permanent with two activated
abilities, or a card castable two ways, carries several, and the board
had no way to say which: `refMap` kept one option per card id, so the
last one quietly won the card, and the others were in no button either
(`looseOptions` drops an option whose card is a control). Legal choices
with nowhere to press them, against the rule that anything the client
can't map stays a button.

Now the card itself is the picker. `useDecision` keeps `cardOptions`
(card id → every option that names it) beside `refMap` (its first, which
is what glows); on a `priority` or `target` window a tap of a card with
more than one **opens a small menu on the card** instead of answering —
`CardMenu`, placed beside the card by the reader's own `place()`, so it
hangs off whichever face is on screen (in hand, on the battlefield, in a
zone viewer, on a focused board) and closes itself when that face leaves
the page. Exactly one tap meaning at a time holds: while the menu is
open it is the control — a pick answers, a press outside, Esc, Cancel or
another tap of the card closes it (the menu leaves the card's own face to
its tap, whose toggle is the close; a press there that closed the menu
too would be undone by the tap that follows it), and the card wears the
menu's ring
(`.bcard.menu-open`, `CardMarks.menu`) so it is clear whose menu it is.
Touch taps the items; the keyboard gets the first item focused, Tab walks
them, Enter and Space pick the focused one, and `1`–`9` answer the menu
exactly as they answer a button panel (`panelOptions` points at the menu
while it is open, and Space steps aside from the pass for as long as
it is). Unplaced it sits
hidden in the corner rather than parked off-screen, because a label's
mana glyphs are lazy images and off-screen they would never load.

A `mana` prompt keeps its pair of buttons (Crystal Vein's "tap" and "tap
and sacrifice"): there a tap of a source is a *selection* towards Pay,
not an answer, so a menu would have nothing to answer with ("Paying with
several sources").

## The rest of your deck, dimmed (2026-09-19)

The other half of the tutor feedback (a tester, 2026-09-18: "showing all of
the contents of your library when you are tutoring… while also still
allowing you to see the contents"). A typed search offers exactly the
legal cards (`docs/engine.md` "A typed library search only offers what's
legal"), which is right — and leaves the player unable to see what else
is down there. The panel now draws the rest of the deck under the legal
options: dimmed chips, not controls. A press reads the card (the card
sheet every option opens, "Decision options link to cards"); nothing
there answers the question, because the engine already said what is
legal.

**Which zone a card is picked from.** `bridge_protocol._zone_index` walks
the seat's own board in the engine result (hand, battlefield, graveyard,
exile, and the zone a commander carries) and stamps every card target's
ref with the zone it is in: `ref.zone`, plus `search_zone` on the request
when every choice is a card and they all share one zone. The stack in the
same result is indexed too, because a spell is a card target — countering
one says `stack`, not "a zone nobody can see". A card no zone claims is
**`hidden`** — a library search, which is the one search
worth drawing the rest around; a graveyard search and a hand discard are
zones the board already shows whole. The engine knows the exact zone
(`game.getState().getZone`) and doesn't send it; `hidden` is what the
result already on the wire can say, and it is enough to tell the three
apart. A search of someone else's library or revealed hand also reads as
`hidden` — the inference below is what catches those.

**The rest is inferred, not fetched.** Nothing hands the client "what's
still in your library". `game/restOfDeck.ts` works it out: the deck's
mainboard (already fetched for chosen printings, `useCardReader`), minus
every card of yours the board shows, wherever it is (your own zones, and
your cards under someone else's control — a permanent you stole is not a
copy of yours, and tokens never were), minus the spells on the stack (the
tutor being resolved is one of them), minus the cards the prompt is
offering. Duplicates are a multiset, so a two-of with one copy offered
still shows one dimmed.

The count is of physical cards, and a board card doesn't always wear the
name its deck line does. A copy (Clone, Phantasmal Image) is named after
what it copies and carries the card itself in `original_card`, so the
Clone on your battlefield is the Clone subtracted — not the card it is
pretending to be. A transformed double-faced card is named after its back
face (Ormendahl, which a precon ships), with the front — the name the
deck lists — in `original_card`, so the back face falls back to the
front. Engine: `Views.permanentInfo` sends `original_card` from
`CardView.alternateName`.

It refuses rather than guesses, because a wrong count is worse than no
list: `null` — nothing is drawn — when an offered card isn't a copy the
deck can still account for (which is exactly what a search of someone
else's library or hand looks like), or when a face-down card of yours
makes every count below it a guess — one the board can't name, since a
face-down card of yours carries the card it is in `printed_name` (#83). It is a pure function of plain data
for that reason: it is the one thing here that could be quietly wrong,
and it can be read, and tested, on its own the day the client has a test
runner ([#28](https://github.com/narfman0/fullpod/issues/28)).

## The stack (2026-09-15)

`bridge_protocol.decision_meta` passes structured stack items through
(`_stack_item`: id, name, source_card, ability_text, owner, targets) —
recorded on `decision.requested`, so replays and undo see the same thing;
the engine builds them top-of-stack-first with ids (`Views.stackItems`). `StackView.tsx` renders a sticky panel in the game area:
top item highlighted, thumbnail, controller, ability blurb, "→ targets";
tap to inspect (live board card preferred). With a non-empty stack the
priority bar says "<top> (<owner>) will resolve — respond or pass". Old
games recorded bare name lists; the client renders those name-only.

**Draggable** (2026-09-17, owner: "make the stack window draggable, so we
can move it wherever we want"). Home is the top-right of the table
(sticky, zero height, so it takes no room in the column) and it covers
whatever is under it — a ring tile, the right end of your creature row on
a phone. Drag it by its title bar (pointer events, so mouse and touch
both work; `setPointerCapture`; a tap on the title with no movement is
nothing) and it becomes `position: fixed` where it was dropped, clamped
inside the table area on *every* render — never under the hand dock or
the action bar, and the viewport changes with the keyboard and
orientation — and remembered per browser (`settings.stackPos`, null until
moved; ↺ on the title takes it home; a saved spot that is off the screen
entirely, the phone turned, is dropped rather than pinned to an edge).
The panel re-renders on every event, so the position lives in the
settings store, and the live spot during a drag is a ref, not component
state a re-render would reset.

## Trigger order: Auto-order (2026-09-18, one answer 2026-09-28)

Playtester feedback: ordering several of your own simultaneously-triggered
abilities one at a time is several taps for a decision nobody is actually
making (which Soul Warden ping goes on the stack first rarely matters).
The engine's "Pick triggered ability" query (`PICK_ABILITY`,
`DecisionRenderer.pickAbility`) asks once per remaining trigger; each
option's `ref.kind` is `"ability"` — the only place that ref kind occurs
(`Views.targetInfo`, `target_type "ability"`, set only for entries built
from an `AbilityView`), so the client can recognize a trigger-order prompt
without any protocol change.

`useDecision`'s `canAutoOrder` is true on a `"target"` decision whose
options are *all* `ref.kind === "ability"` and there's more than one (a
single trigger has nothing to order); `ActionBar` then offers an
"Auto-order" button alongside the trigger buttons themselves. Clicking it
answers the prompt with the engine's own first-listed option as `auto:N`
— `{choice: N, remember: "rest"}` on `choose_action` (`engine.md`
"Remembered answers"): that trigger goes first and the seat puts the rest
of the run on the stack itself, in the engine's order, asking nothing more.
One round trip, one `decision.taken` in the log ("… first, the rest
auto-ordered", `auto_order_label`); the triggers the seat then orders are
its own non-questions and reach no log, replay or undo — the same shape a
remembered answer has. The LLM pilots send the same `auto:0`
(`pilot.routine`), so a pilot's run of fifty triggers is one answer too.

**Why the engine, not the client** (2026-09-28). The first cut kept a
client-side mode that answered each prompt of the run as it arrived — one
round trip per trigger, and a bug on the way (the mode ended on the null
render between one prompt's `decision.taken` and the next's
`decision.requested`, so a player ordering fifteen Avenger of Zendikar
triggers pressed "Auto-order" fifteen times; report `b1e2a45dc3`). The
report's capture was fifty-three triggers of three rules texts, every one
a prompt: XMage orders identical triggers by itself only when every
trigger still waiting reads the same, and a landfall board is never that.
The run now lives where the question is asked (`SeatPlayer`), so the
client keeps nothing: a trigger-order prompt that comes back is a new run
— a trigger the person was not asked about joined it — and the button is
back with it. Known limit: the order is the engine's (the order the
triggers were put up in); a person who cares which goes first orders by
hand, or remembers one first/last (the engine can, `remember: "first" |
"last"`; the board has no gesture for it yet).

## Attacking at a pod: who each attacker attacks (2026-09-18)

With two or more opponents the engine asks, after every attacker, which
player, planeswalker or battle it attacks (`HumanPlayer.selectDefender`;
`engine.md` "batch combat"). Before `pin/2026-09-18q` that question
broke the seat's batch — "Combat declaration interrupted" in the log,
the question as a stray target prompt, then the attackers window again
with nothing to pick and "No attacks" meaning done: three prompts for
one creature, 2N+1 for N. Now the attackers window lists the
`defenders` and the declaration names one per attacker.

**The control.** Tap creatures as before; with more than one defender
the bar then says "Now tap who they attack", the opponents' seat heads
become targets (and a planeswalker or battle lights on the board), and a
tap sends the selection there: those creatures show the ⚔ badge and the
bar counts "2 at Pat, 1 at Sam". Select more, tap another seat. Tapping
a declared creature takes it back out. "Everything" lights every
attacker and waits for the one seat tap (`atk:all>P2`). "Attack" sends
`atk:p1>P2,p3>P3` and is held while a selection has no seat yet. With
one defender nothing changes: the engine assigns it. An attacker the
engine restricts (goaded, "can't attack you") carries its own subset
on its option, and a tap on a seat it may not attack leaves it selected.
The engine's re-ask once everything is attacking comes flagged
`confirm`: the bar reads "Everything is attacking." with one "Done"
button (the `no` the engine takes as its ok). The log line names the
seats: "Attack Pat with p1, p3, Sam with p2". With an attack tax in
play (Propaganda, Ghostly Prison) "Everything" asks "Pay {2} to attack?"
for each taxed creature in turn, with the mana prompt after each yes;
a no leaves that creature home and the rest still attack, with no
second "Done" (`engine.md` "Attacking with everything against an attack
tax"). Before `pin/2026-09-23b` it attacked with nothing at all. Pilots see the defenders
in the question and answer the same ids; a bare `atk:p1` still works
for anyone — the engine's own defender question arrives as a target
prompt and the declaration carries on after it.

## Attackers name their defender (2026-11-02, #89)

Every attacker on the table carries the ⚔ badge for as long as its combat
group is on the board — any seat's attack, at any window, not only your
own declaration or the attackers on you at your blockers window — and
the badge says whom it attacks: `⚔ → tester` where the card has room (a
ring tile's mini card shows the ⚔ alone), "Attacking tester" as its title
on hover, and a planeswalker or battle as `Jace (Kraum)`. Hovering the
badge lights the defending seat's head (`.defending-lit`). The source is
`board.state.combat` (`api.md`), whose groups name each defender by seat
id; `game/combat.ts` folds the newest board's groups into the decision's
marks (`withAttacks`: `attacking` plus `attacks`, attacker id → defender).
XMage's own log line ("… attacks tester, Kraum with 3 creatures") is left
as it is.

## Blocking: only the blocks the rules allow (2026-09-23)

XMage's blockers window lists every untapped creature that could block
*something*, and checks a pair only when the attacker is picked, in its
"Select attacker to block" question. Game `c827ca01565e` showed the
cost: Firkraag (flying) attacked, the window offered Slug Token and
Gingerbrute, and pairing the Slug with Firkraag led to that question with
no attackers in it — a Cancel-only dead end, twice. With a second, ground
attacker the same pair was worse: the engine picked the only legal
attacker itself and the Slug blocked the wrong creature.

- **The decision says which pairs are legal** (`pin/2026-09-23c`). Each
  `blocker` choice carries `can_block: [attacker ids]`, asked the way the
  engine asks (`Blocks.canBlock`: the attacker's combat group is attacking
  this creature's controller, and `Permanent.canBlock` passes — evasion,
  restriction effects). A creature that can block none is still sent,
  with `can_block: []` and `block_reason` — the attacker's evasion
  keyword when the seat can name one ("can't block Wind Drake
  (flying)"), else "can't block any attacker". The option's `ref` carries
  both; LLM pilots see "X can block: …" lines and `blk:` pairs outside
  `can_block` are illegal for them.
- **The board lights only legal pairs.** A blocker with no legal attacker
  is dimmed and not tappable, and the bar says why — once per reason,
  not once per creature (below); with a blocker picked, only the
  attackers it may block light up and the rest dim. When no creature can
  block anything the bar says "Nothing you have can block." and No blocks
  is the one (primary) button — the engine asks, so the person sees why
  nothing is offered rather than the question being answered for them.
- **A batch never strands you.** `blockers=b:a,…` checks every pair first;
  an illegal pair is dropped with a chat line ("Runeclaw Bear can't block
  Wind Drake (flying)"), the legal ones are declared, and the confirm is
  left out, so the blockers window comes back with what stands. Only
  illegal pairs: refused (`invalid_choice`, the reason as the error). If
  the engine still asks "Select attacker to block" without the batch's
  attacker, the seat cancels it itself, drops the pair and hands the
  window back with the same line; a defender question with nothing to
  pick in an attack batch is cancelled the same way.
  `seat_loop.unassigned_blocks` stays as the backstop for anything the
  check can't foresee.
- **Menace is a check of the whole declaration.** "Can't be blocked except
  by two or more" passes the per-pair check, so the incoming attacker
  carries `min_blockers`. The engine, given a lone blocker, discards it at
  confirm, logs "Boggart Brute can't be blocked except by 2 or more
  creatures. Blockers discarded." and — when enough creatures could block
  it — asks the blockers window again (no dead end; accepted as-is when
  not enough could). The board holds Declare (and Space) with "Boggart
  Brute needs 2 or more blockers" until it has enough or none.

- **Only `blocker` options block, and a tap on an attacker pairs first.**
  The blockers window carries everything else the person may do there
  too — casts, mana sources, and an "any player may activate" ability
  (Squallmonger, the Mongers), which can sit on the attacker itself.
  The blocking maps (`legalBlocks`, the dimmed cards, the bar's reasons,
  "Nothing you have can block") are built from `blocker` options only;
  with a blocker picked, a tap on an incoming attacker is about blocking
  it, whatever else the card offers; any other option on a card taps as
  it does at priority (its menu for several). Report `32f3a1b6c0`: every
  option's card read as "your creature", so the tap on Squallmonger
  picked it as the blocker, dropped the Zombie and no block could be
  made.

`BlockLegalityTest` plays the three cases: a flyer against a ground and a
reach creature, the same with a ground attacker beside it, and a menace
attacker with one blocker.

### The bar says why, once (2026-09-28)

Report `34777ca4a1`: a landfall board — 24 Beast tokens, 24 Moloids, 10
Plants and three named creatures — against a flying Vilis, Broker of
Blood. Every one of the 61 got its own "<name> can't block Vilis, Broker
of Blood (flying)" in the bar, the bar grew to the text, and the
battlefield (with the one creature that *could* block) scrolled out from
under it. "The bar names it with its reason" above was written for a
handful of creatures.

- **One line per reason** (`blockReasons.ts`: `groupCantBlock`,
  `NAMED_LIMIT`). The dimmed blockers are grouped by the seat's
  `block_reason`, in the order the reasons first appear; up to three are
  named (linked, "Bear, Elf and Ox can't block Wind Drake (flying)"),
  more are counted ("61 creatures can't block Vilis, Broker of Blood
  (flying)"). The dimmed cards on the board are the list; the bar's job is
  the why. Distinct reasons stay distinct lines — a creature that "can't
  block any attacker" beside the flyer's line — and the attacker's name in
  the reason is a mention that opens it.
- **The card still answers for itself.** The reason the bar no longer
  lists per creature is on the creature: the card sheet (hold /
  right-click) and the desktop hover peek show "Can't block Vilis, Broker
  of Blood (flying)" under the rules text (`useDecision.whyDimmed`, the
  `dimmed` prop of `CardDetail`), the way an unlit hand card shows why
  it can't be activated.
- **No message hides the board.** A backstop the bar should have had:
  `.action-text` stops at three lines (`max-height: 4.2em`) and scrolls
  inside them, and the button panel's `.decision-message` at six, the
  same way `.action-buttons` and `.decision-options` were already capped.
  With the old per-creature text injected, the bar holds at 60px against
  726px (desktop) / 1350px (phone) of text; the table keeps its height.
  `shortBlocks` (menace) and "Not targetable" lists are bounded by the
  board but go under the same cap.

Known limit: the client has no test runner ([#28](https://github.com/narfman0/fullpod/issues/28)),
so the grouping was checked against the report's captured decision by
hand (61 → one line) and the layout with the real `ActionBar` and
`Table` mounted on the captured board at desktop and phone widths.

## Pass all: clearing a stack of several items in one tap (2026-09-18, reworked 2026-09-28)

Playtester feedback: a priority window with several triggers on the stack
(five Soul Warden pings, say) meant five separate "respond or pass"
prompts, one tap each, even with nothing to add at any of them.
`should_auto_pass` (`bridge_protocol.py`) deliberately never fires on a
non-empty stack — a stack is "something to respond to" by that heuristic's
own rule — so this is a different, explicit action: the player saying "I
have no responses queued for any of these."

`useDecision`'s `canPassAll` is true on a `"priority"` decision whose
`stack` has more than one item, and "Pass all" *is* the held Pass menu's
"Pass until the stack resolves" (below), one tap from the bar: it sends
`{"type": "pass_until", "until": "stack_resolves"}` and the driver takes
it from there — every pass a held `decision.taken` on the stream, the
waiting bar saying `Passing — holding for the stack to resolve… Stop`,
a reload showing the same run. One rule, one code path.

The first cut (2026-09-18) was a client effect: it recorded the identity
of every item on the stack when pressed and answered "no" at each
following priority window while the stack stayed a subset of that set,
stopping at the first item it had not seen. The rule read a new item as
"someone responded" — and in a Meren game, or a Scute Swarm one,
resolving an item is what puts the next ones on (a creature dies, Meren
triggers; a land drops, every Swarm triggers), so the run was one pass
long at every step: prompt, CPUs think, prompt with the stack again.
Report `4e5cd87f03` in the reporter's words: "it only seems to pass on a
single stack object"; the owner's Meren game the same day: "it should
just think and block." The hold's rule below — pass through the
triggers, stop at a response — is the fix, and moving "Pass all" onto
the hold gave it the rule for free and retired the effect (its
null-`pending` gap between prompts, its own end conditions).

**The wording** (2026-09-29, issue #37, the same report): with the run
fixed, the reporter still had to ask what "Pass all" does — the button
named an action, not what it holds for or where it stops. Every hold now
says both, in one set of words (`web/src/game/passUntil.ts`) so the
button, the menu, the waiting bar and the log agree:

- *what it holds for* is the driver's own reason,
  `bridge_protocol.PASS_UNTIL_REASON`, word for word — `holding for your
  turn` / `… the previous seat's end step` / `… the stack to resolve` —
  the text the log already puts on every held pass (`Pass — holding for
  …`) and the waiting bar reads back off it. The client can't reach the
  server's table (it is not on the API surface), so `PASS_UNTIL_REASON`
  is mirrored there and the two change together.
- *where it stops short* is one phrase per hold (`PASS_UNTIL_STOPS`):
  `stops early if you're attacked` (until my turn), `stops early at your
  turn or if you're attacked` (the previous seat's end step), `stops
  early if someone responds` (the stack).

"Pass all" and each menu item carry `Pass — <reason>; <stops>. Blocks,
targets and choices are still asked.` as their hover title; the waiting
bar carries the same title while a hold passes (looked up from the
logged reason, so a reload says it too); and each menu item shows its
`stops` phrase as a second line under the label — the one place a
touch player reads it, since a title never shows on a phone. No prose
on the bar itself: a title on hover and one line in the menu.

**The bound** (owner, 2026-09-29): a hold is never "pass forever" — at
its widest it is "until my turn", and the words say no more than that.
The previous seat's end-step hold ends at your turn if that end step
went by unasked; the turn holds end when you are attacked; the stack
hold is tighter still — it ends at an empty stack, which it reaches
inside the step since a stack resolves before its step ends, so it
never crosses a turn, and it ends at the first response. No hold
answers a non-priority question (blocks, targets, mana, a may); those
are asked with the hold on behind them. The wording follows the
driver's rules below; it changes none of them.

## Hold Pass: "Pass until…" a chosen window (2026-09-18)

Playtester feedback (a tester's friend, relayed 2026-09-18): floating mana
for an instant on an opponent's turn, deciding nothing on the stack is
worth a response, then wanting to hold that mana until just before your
own turn — which meant tapping Pass at every smart stop between here and
there. Smart stops (`should_auto_pass`, `game-runtime.md`) are a fixed
per-seat default and can't know the plan for held mana; full control is
the opposite lever and is untouched by this. A hold passes the
conditional stops too (beginning of combat, the window after your
blocks): they are plain priority, which is what a hold is for. A hold
ends the moment its window arrives, before the silent pass of an empty
window can eat it — and a hold aimed at the previous seat's end step is
over once your own turn comes, since that end step may have gone by
with nothing castable (2026-09-19: the first day End Turn windows
reached the seat, the hold walked through the player's own main phase).

**The control.** On a priority window Pass is a *split button*, `[ Pass ][ ▾ ]`
(`.split`): a tap on the `▾` half opens the menu — the standard "this
button has more" affordance (toolbar split buttons), findable without
knowing any gesture, and it works for mouse, touch and keyboard. A *hold*
on the Pass half (`useLongPress`, the same ~450 ms hold / right-click /
phone long-press that reads a card) opens it too, as the fast path; a
fill sweeps the half for the hold's 450 ms (`.pass-hold:active::after`,
off with motion off) so the hold reads as doing something before the
menu lands. Asked by the owner (2026-09-18) whether there is a more
expressive "holdable" marker than a caret: there is no Unicode or
platform icon for long-press (iOS and Android deliberately mark nothing;
`touch_app`-style glyphs are onboarding art, not inline affordances) and
⌃ is the Control *key*, so the split button — a real control, not a hint
— is the answer. The menu takes the button's place in the same row:

- Pass until my turn
- Pass until *<previous seat>*'s end step — the seat before yours in table
  order (the board lists seats in that order), whose end step is the last
  window before your untap; the "just before my turn" case
- Pass until the stack resolves — offered only with something on the stack

A plain press is still a plain pass; a keyboard press (`click` with
`detail 0`) too. Cancel, or a new question, closes the menu. Picking one
sends `{"type": "pass_until", "until": …}` on the socket (`api.md`), which
— like undo — answers the pending decision with a marker
(`__pass_until__:<kind>`) rather than adding a second decision channel.

**The driver** (`seat_loop.human_loop`, `bridge_protocol.PassUntil`): the
marker is itself a pass at that window, and it arms a per-seat hold
(`XMageGame.pass_until_by_seat`) that overrides the fixed stops: every
following window that `should_auto_pass` would have asked at — their
Declare Attackers and End Turn stops, and every spell and ability they
put on the stack — is answered "no" by the loop. Three things end it:

- *reached*: the chosen window is here — the first window of your own turn
  (any step; the ordinary stops take over from there, so in practice you
  are asked at your precombat main), the previous seat's End Turn step,
  or an empty stack. That window is handed to the normal flow, not passed.
  There is no re-arming: the chosen window is where you wanted to be.
- *attacked* (2026-09-22, report `faa6e83d5c`): "Pass until my turn" or
  "…'s end step" ends when you, or a planeswalker or battle you control,
  is attacked. Their Declare Attackers window is the one chance to act
  before blocks with the attack known — the reporter wanted to spin
  Sensei's Top and cast a spell to save an attacked Oko, and the hold
  had passed that window, so the next question was blocks. The window is
  handed back like a reached one (it is one of the fixed stops, so it is
  asked, unless there is nothing castable). The hold *ends* rather than
  staying armed for after combat: being attacked is news the plan behind
  the hold did not have — the premise that ends "until the stack
  resolves" at a response — and after combat the fixed stops are
  back, one tap from re-arming. The seam is the priority result's
  `combat` groups (`attackers_on_you`): a group's `defending` is the
  defender's name (the bridge's `CombatGroupView.getDefenderName`, no
  id), matched against your board entry's name and your own
  planeswalkers' and battles' names. The engine record confirms the
  window: the attack is declared at the start of the step and the
  priority result there already carries the groups (the goldens'
  Declare Attackers priority windows all do). The attackers already on
  you when the hold was armed are snapshotted (`armed_attackers`), so a
  hold armed mid-combat, after seeing the attack, isn't ended by that
  same attack; a new one (an extra combat) ends it. An attack on
  another seat is still passed: that is what the hold is for.
- *stopped*: you say so (below). Nothing else does, and a hold is never
  re-armed on its own.

Anything that isn't a plain priority window — a target, a mana prompt,
blocks, a may-ability, a trigger to order, a question — is asked as usual:
the "never eat a real decision" rule, across steps and turns. **The hold
survives it** (2026-09-19): once the question is answered the loop goes
back to passing plain priority until the chosen window, which is XMage's
model — F9 stays armed through blocks and targets and only your next
turn, or F3, clears it. The first cut dropped the hold at such a
question, so against an opponent who attacks every turn "Pass until my
turn" reached blocks and then asked at the End Turn stop after them: not
what the label promises. The one hold a question can end is "Pass until
the stack resolves", and only a question over a stack someone has
responded to (next paragraph): a trigger that asks *you* something — a
target for Meren's trigger, a Soul Warden's "may", an order — is asked
with the hold still on behind it (`Still holding … · Stop`), and the
passing resumes after the answer.

What the opponents cast on the way is the hold's own business. "Pass
until the stack resolves" is about the stack it was armed against, and
**a response is not a consequence** (2026-09-28, report `4e5cd87f03`; the
owner's Meren game): a seat responding is a spell cast or an ability
activated during the run — a decision by a seat, any seat's, since you
cannot act while held — and the hold ends there, the window asked. A
triggered ability joining the stack is the stack *resolving* — a creature
dies and Meren triggers, a token enters and the Wardens trigger, a land
drops and every Scute Swarm triggers — and the hold passes on through it,
however many join and whoever's they are, until the stack is empty. The
seam is `kind` on every stack item (`spell` / `activated` / `triggered`,
from the engine's `StackAbilityView.getAbilityType`, `pin/2026-09-28b`,
`engine-ui-surface.md`): `PassUntil.responded` is "an item on the stack
that was not in `armed_stack` and is not `triggered`" (`_responses`), and
`covers` is its negation on plain priority. An item with no `kind` (a
record from before the pin) counts as a response, which is the rule the
first cut applied to every new item — one pass long at every trigger the
resolution added, which is what both the report and the owner saw. An
opponent's own trigger can still be a threat you would have answered, but
that is true of every trigger on the armed stack too, and arming the
hold said "nothing here is worth a response"; the lever left is Stop. A
copy of a spell (storm, Twincast) is a `spell` and ends the hold even
when a trigger made it: rare, and the cautious reading.
"Pass until my turn" and "…'s end step" pass those
windows: on an opponent's turn nearly every window a player sees *is*
one of their spells (the stops are silent with an empty stack), so the
first cut, which applied the unchanged-stack rule to every kind, ended
"Pass until my turn" at the opponent's very next spell — one pass long,
and reported as not working (owner, 2026-09-18; a scripted game against
the CPU dropped five holds out of five that way). XMage's own F9 has the
same shape: skip to your next turn, ignoring the stack, still asked for
blocks and targets.

`is_empty_priority_window` and `should_auto_pass` still run first, so a
hold only ever changes windows the player would otherwise have seen.

**The log.** A silent auto-pass has no event; a held pass is what the
player asked for, so every one is a `decision.taken` for the seat with the
label `Pass — holding for your turn` (or `… the previous seat's end step`
/ `… the stack to resolve`) — the marker's own `decision.taken` reads the
same — so a replay shows the passes, not a turn that played itself. The
client reads the run off the stream (`useGameRecord.holding`: the seat's
last decision event is one of these passes and nothing has been asked
since) and the waiting bar says `Passing — holding for your turn…` instead
of "Waiting for the opponent…", so it doesn't look frozen; a reload shows
the same. Stopping a hold is a player action, so it is on the stream too:
an `engine.message` for the seat, `Stopped holding`, carrying `hold_ended`
— which is what ends the client's run, since the last *decision* event is
still a held pass. No engine change: XMage's own F9/F10/F11 pass-until
flags exist but are unwired from the JSON API, and this is a variant of
the Python loop, not new rules logic.

**Stopping (the F3).** A hold that survives blocks needs a way out: after
blocks the driver resumes passing at once, so a player who now wants a
combat trick would have no window to ask for one. Two places say the hold
is on and offer `Stop`, both sending `{"type": "pass_until", "until": null}`
on the socket (`Game.stop_pass_until`: the hold is dropped, *nothing* is
answered — a question the seat is sitting on stays theirs — and the next
window is asked as usual):

- the waiting bar while the hold is passing (`Passing — holding for your
  turn… Stop`);
- the question asked during a hold (`Still holding for your turn after
  this · Stop`), in the action bar and the button panel alike — a
  may-ability or a trigger to order is asked there. The client can't
  derive "armed" from the stream once held passes stop being the last
  decision event, so `decision.requested` carries `holding: <label>`
  whenever the driver asks with a hold armed (`decision_meta` is the seam).

Because stopping answers nothing, that request still says `holding`
afterwards — so the note is not rendered from it alone: a `hold_ended`
message for the seat later than the request (`useGameRecord.holdStopped`)
turns it into `Hold stopped`, with no link, rather than leaving a Stop
standing for a hold that is already gone. The same reading covers the gap
after the question is answered, where the seat's last decision event is
that answer and not a held pass: the bar takes the label off the request
(`useGameRecord.holding`) and goes on saying `Passing — holding for your
turn… Stop` until the next held pass or the `hold_ended`. And a refusal
from the socket (`Nothing to stop: no hold is armed`) is shown where the
player acted, next to the question, like a decision that couldn't be sent.

**Known limits.** "Pass until my turn" from your own turn is a no-op (the
next window is already yours). `pass_until_by_seat` lives in memory, so a
server restart drops an armed hold while a resumed stream still reads as
holding — Stop then comes back "Nothing to stop", which the panel now
says instead of swallowing. A hold asks every forced decision on the
way — blocks when an opponent attacks, a target their spell makes you pick
— so an attack every turn still means a question every turn; what it no
longer costs is the stops after it. The defender match is by name (the combat groups
carry no defender id), so an opponent's planeswalker with the same name
as yours — a copy of it — being attacked ends your hold too: an extra
question, never a missed one; `defending_id` on the bridge's combat
groups would make it exact. The previous-seat label on the menu is taken from the board's seat
order; the driver uses the table's own order (`prev_seat_user`) so a
mismatch could only mislabel, never mis-stop.

## Closed zones: graveyard and exile (2026-09-16)

Graveyard and exile were only reachable by focusing a seat, so in practice
nobody found them. They are now permanent fixtures on every seat: a pair of
piles (`ZonePile`) parked at the right of that player's battlefield, which
is where the XMage client keeps them relative to a player. Both the ring
tiles and your own board carry them (`.seat-body` is a flex row: battlefield
grows, `.zone-strip` is fixed at the right); the focused-seat view keeps its
full rows, which is what "up close" means. Your own board narrower than
520 px (a portrait phone, the middle column of a landscape one) moves the
strip to a row of its own above the battlefield, right-aligned, by a
container query on `.my-board`: beside the battlefield it held a ~130 px
column (~190 px with partners) down the board's whole height, and the
battlefield got two cards a row (one with partners) over empty space
under the strip. Ring tiles do the same under 230 px, below their mini
battlefield.

A pile shows the **count**, a GY/EX label, and the first card's art dimmed
behind it. It keeps its place when empty (dimmed, not clickable) so the zone
has a fixed home rather than appearing and vanishing. Art only — never the
text fallback: a card name behind the number is illegible at 38×52, and
text-only mode has to stay usable.

Tapping opens `ZoneViewer`, a sheet over the board with every card at hand
size, reusing `CardRow` — so tap-to-answer and hold-to-read (`CardSheet`)
work exactly as they do on the battlefield. Your own hand opens the same
viewer from the dock's label ("A big hand fans"); it is the one zone in
there that is not sorted by name, so its subtitle drops that clause.
Answering a decision from inside the viewer closes it; holding to read does not, so the sheet stacks and you
come back to the list. Escape and the backdrop close it.

The state lives in `Table`, keyed by **seat name** rather than the player
object (the board is replaced wholesale on every update), so replay and
spectator views get the zones for free — both render the same `Table`.

**Decision-aware.** A pending decision can target a card in a closed zone
(reanimate, flashback, escape). If any card in a zone is in
`marks.actionable`, the pile glows and carries a dot — otherwise the only
clue is a bare name in the button row.

**Plays from a closed zone are plays** (2026-09-18, engine
`pin/2026-09-18s`). A card castable from your graveyard (flashback,
escape, unearth, Muldrotha) or from exile (an adventure's creature after
the adventure, foretell, an impulse draw's "you may play it this turn")
used to reach the board as "Bonecrusher Giant (activate)": no cost, no
zone, a loose button, and nothing lit — the engine had it in
`canPlayObjects` but the renderer set `from` only for the library top
and the command zone. Now the option is a cast (or a land play) *from*
that zone, labelled with how it is cast in the cost's place — "Think
Twice (cast · Flashback {2}{U} · from graveyard)"; an adventure's
return shows the creature's own cost, not the view's joined halves —
the card carries `playable` in its zone, so the pile lights the way a
target in it does, and the viewer's card is the control: tap it to
play. Pilots read the same label. The `zone-plays` golden (Think Twice
and Bonecrusher Giant against a wall) replays both on every build.

**Opponents' zones are readable too**, deliberately: reading an opponent's
graveyard is normal Commander decision-making, and the board carries
every seat's zones.

Limits, both in the engine's board rendering (`Views.players`):

- **There is no "top of the graveyard".** The board sorts graveyard and
  exile by card name, not zone order, so the viewer says "sorted by name"
  and the pile art is explicitly decorative. Cards that care about graveyard
  order can't be reasoned about from this UI (nor from the LLM's board
  state, which reads the same data).
- **Exile is one flat pile per player.** XMage groups exile into named
  windows ("exiled by X", face-down vs revealed); the board flattens that,
  so a Bojuka Bog exile and an adventure card sit in the same list. Names
  come from `CardView.getDisplayName()`, which the engine builds per
  player — a face-down card is "Foretell: <name>" on its controller's
  board and "Foretell" on everyone else's, and a spectator reading the
  controller's board gets the bare kind ("Face-down cards", #83).

## Continuous boards (2026-09-16)

Board updates used to arrive only at the human's own priority stops, so
between them the board jumped with everything already moved. Today every
decision the engine asks a seat — including the routine windows the
driver auto-passes, several per turn — carries that seat's board, stack
and combat, and `_emit_board` sends each distinct one as `board.state`.
It gates on *content*, not `game_seq` (the engine's seq doesn't tick on
every view change). The stack panel therefore shows between the seat's
own stops, and cards move as the engine moves them. (The previous engine
achieved this with a per-seat state log tailed by the server; the shape
is the same to the client.) Sizes: ~2 KB per lean board at turn 3. Since
#76 the gate is the stream's: each board is stored as its change from the
seat's previous one, and an empty change with nothing else new is not
appended; the client folds the changes back into boards
(`replay-notation.md` "Boards are changesets").

## Motion (2026-09-16)

Fast, Arena-like, and switchable off. Every motion is a rendering of an
event, never a diff of two boards on the client: `board.state.moves` (zone
changes since the previous board) drives cards flying between zones — hand → stack on cast,
stack → battlefield/graveyard on resolution, → graveyard/exile piles,
draws from the seat — as ghosts in a fixed overlay (`motion.ts`,
`playMoves`, Web Animations API, 180 ms, pointer-events none; a new burst
drops ghosts still in flight). Anchors are `data-id` on every rendered
card, `data-more="<zone>:<player>"` on a row's "+N" marker (where a card
the ring tile's cap hides is — a move to or from it lands there, sized
like the source), `data-zone="<zone>:<player>"` on piles, battlefields,
the hand dock and the stack panel, and `data-seat` on seat headers (the
fallback for hidden zones: library, an opponent's hand). `useBoardMotion` (`game/`)
captures rects after every render (`useLayoutEffect`) so the previous
render's rects are the "from". Attackers nudge toward the seat they attack when combat
first appears (`playAttacks`, direction from the defending seat header's
`data-seat-id`, the seat id `board.state.combat` names; the nudge
animates the `translate` property, which applies in screen space, so a
tapped attacker turned by `rotate` still steps the right way). Life totals
flash and float their delta (`lifeChanges`, `.life-tick`). Tap/untap
transitions were already CSS and now animate because boards are
continuous. The replay honours the same setting and plays a stop's moves
when stepping forward one stop (jumps don't animate).

## Settings (2026-09-16)

`settings.ts` is the one place preferences live (`fullpod.settings` in
localStorage; the old `fullpod.cardScale` migrates once):
motion (System / On / Off — System resolves `prefers-reduced-motion`),
card size (overall and per area; "Table layout"), tapped cards, full
control, whether the log is open (`logOpen`; below) and where the stack
panel was dragged to (`stackPos`; "The stack"). `SettingsSheet` opens
from the game header and the lobby account bar.

**The game log** (2026-09-17, owner: "an 'x' to close the game log, and a
small game log icon on the board to open it" instead of a settings row,
a header button and a key): the log panel's heading carries a × that
closes it; closed, its grid column goes (on a desktop it used to be
always there) and a small lined-page icon sits at the right end of the
game header — the same spot on a phone and a desktop, sticky so a
phone's scrolling header keeps it in view — and opens it. Open/closed is
`logOpen` in `settings.ts`, per browser like the rest, defaulting to
open where there is room beside the table (the same wide-and-tall test
as the card scale) and closed on a phone, where the log is a drawer
under the board; the old `showLog` key is dropped on load. The settings
row, the phone-only "Show log" header button and the `L` key are gone.

**The table's chat** (2026-09-19, `Chat.tsx`; the feature is
`game-runtime.md` "Player chat"): the log's sibling, not the log. Both
sit in one rail beside the table (`.rail`, the grid column the log used
to own on its own; with both closed the column goes), the log above and
the chat below it, each with its own × and its own icon at the right end
of the header. Chat lines land in the game log too — they are events —
but the conversation is read and written in one place: the messages,
mine marked, and a composer under them that Enter sends. The composer
shows for a seated human only, with a one-line note that the chat is
part of the game's record and anyone who can watch can read it; a
spectator sees the panel without it, and a game whose rules turned chat
off has no panel at all. A line the server refuses comes back to the box
with the reason under it, so a rate limit costs a pause and not the
sentence. Open/closed is `chatOpen` in `settings.ts` beside `logOpen` —
open where there is room beside the table, a drawer on a phone, where the
header's icon carries the unread count. Unread counts what was said while
the panel was closed and you were watching: the socket's hello says where
the record stood when you connected (`last_seq`), and that much reads as
already read, so joining or reloading into a chatty table opens with no
badge of history.

**Rounds** (2026-09-17, owner: "instead of Tn ... remove that label
entirely, and put rounds up top"): the action bar's context line used to
start with the engine's turn number ("T7 · Precombat main · your turn"),
which counts every player's turn and means nothing at a table. It is
now "Precombat main · your turn" (`prettyContext`; it names the step,
not the phase, so the five combat windows read "Declare attackers",
"Declare blockers", "Combat damage", "End of combat" — the step names the
pass-until menu uses), and the header shows
**Round N** after the title. Rounds come from the event stream
(`game/rounds.ts` `roundAt`): every turn opens with an `engine.message`
"— Turn N (Player) —"; round 1 starts at the first, and a new round when
a turn begins for a player who already had one this round — so a table
that loses a player keeps counting and a duel's rounds are its turns.
Turns are keyed by number with the last line for a number winning, so an
undo (the engine announces the turn again) doesn't count twice. For this
the server now holds turn 1's line, which the engine fires before the
starting player is chosen, until the first step that names one
(`engine_record.py`; the log no longer shows "(None)"). The replay's
position readout says `R2 · T7 · 5/40`; its turn buttons stay turns. `.game` / `.replay` carry
`data-motion="on|off"`, and one rule (`[data-motion="off"] *`) kills every
animation and transition — a real off, not a slower on — replacing the
per-rule reduced-motion media queries.

**Tapped cards** (2026-09-17): how far a tapped card turns — Tilt (8°,
10° for ring minis), 45°, or 90° (the default: a quarter turn, the real
thing; owner decision). One attribute, `data-tap="tilt|45|90"` on `.game`
/ `.replay`, and CSS keyed on it; the whole card turns, badges and glow
with it, as on paper. The turn is the `rotate` property rather than
`transform`, so the press (`scale`) and the selection lift (`translate`,
screen-space, so a turned card lifts up rather than sideways) compose
without a per-mode rule. Layout, the decision: a turned card's box stays
upright, so at 45° and 90° the tapped card gets margins that grow its
margin box to the turned card's bounding box — H×W at 90°, the diagonal
square at 45° — from `--cw` / `--ch`; nothing overlaps, and a row of
tapped lands is as short as on paper (a row can grow at 45°). Tilt leaves
the box alone and lets the corners overlap the neighbours a little, which
is why it exists: a tapped row keeps its width on a phone, where at 90°
three tapped creatures wrap to two lines. Verified in the harness at 390
and 1440 px, scale 1–3, ring, own board and focus view. Known limit: a
tapped host with tucked attachments is shorter than they are, so the
attachment peeks out below as well as above.

## Counters (2026-09-16)

Two different things are called counters and they arrive in different
places, which is why Meren's experience was invisible: counters *on a
permanent* (+1/+1, charge, stun) ride on `BoardCard.counters`, counters *on
a player* (experience, poison, energy) on `BoardPlayer.counters`. The board
had always carried both (`player.getCounters()`); the client had no field for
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
  Since #78 (2026-10-06) the stream carries `rules` only where the card
  index can't stand in for them (`board_text`; replay-notation.md "Printed
  text stays out of the stream"), so a card that is its printed self reads
  "Printed text" from the index: the live game's `cards` map and the
  replay's, which opening a sheet fills for a name nothing prefetched (a
  graveyard card under the top one, a revealed card). Text-only mode reads
  the same entry; it never needed the art.

Since 2026-09-17 the command zone carries **commander damage dealt** per player (`damage_dealt`; the slot shows the highest as ⚔N). Before that it was not sent, so not shown: **commander damage** (per-player,
per-commander) — the obvious sibling and a fork change when it matters.

## Tap your own mana first (2026-09-16)

Reported by a friend: Crystal Vein (`{T}: Add {C}` / `{T}, Sacrifice: Add
{C}{C}`) next to a Forest, casting a `{2}` artifact — they wanted to
sacrifice the Vein and keep the Forest up, and there was no way to say so.
The TODO's first diagnosis (two options with the same card collapsing in
`refMap`) turned out not to be the path: no human game has ever received a
`mana` decision. The engine auto-tapped every payment for humans (battlefield
order, pool first), so the Vein's "1 or sacrifice for 2" ability question
only arrived after the Forest was already tapped, and picking the
sacrifice then overpaid.

The fix is Arena's model: **tap your own sources before you cast, and the
payment spends the floating mana first.**

- Engine: `offer_mana_sources` (a per-seat setting on `create_game` /
  `set`, on for people, off for pilots) adds permanents whose only plays
  are mana abilities to `GAME_SELECT` choices as `action: "mana"` with
  their `mana_abilities`.
  Choosing one sends the permanent; XMage activates the ability (asking
  which when there are several — that prompt is a normal button panel) and
  the mana floats. `pass_priority`'s playable check ignores them, so a seat
  with this on is not stopped at every window for its lands. Pilots never
  turn it on. Golden: `test_golden_crystal_vein_manual_mana.py`.
- Server: `_human_loop` enables it per human seat; `options_for` labels
  the choice "Crystal Vein (tap for mana)" with the abilities as `detail`,
  ref kind `mana`; `is_empty_priority_window` treats a window whose only
  choices are mana sources as empty, so smart stops are unchanged.
- Client: mana refs are tappable but never glow (`CardMarks.mana`, class
  `mana-source`) and don't count as "something to play"; the action bar
  adds "Tap a land first to choose what pays." The seat head shows the
  floating pool as mana glyphs (`mana_pool` on `BoardPlayer`) so a tapped
  source is visibly banked rather than lost.

**A deep pool reads as a number** (2026-09-24). Playtested against a tester
who gave their opponents a great deal of mana: thirty-odd identical pips in
the seat-head chip, which nobody reads as "30". Past three of a colour a
run of glyphs stops being a quantity you can see, so `floatingMana`
collapses that colour to a multiplier — `{W}{U}{B}×12`, at most three
glyphs per colour, six colours, so the chip is bounded. The count goes
**after** the glyph: `30{C}` would read as the cost `{30}{C}`, since a
leading numeral is itself a mana symbol everywhere else on the board. Per
colour rather than on the total, because `{W}{U}{B}{R}{G}` reads perfectly
and shouldn't collapse. The chip's tooltip spells the whole pool out
("Floating mana: 30 colorless — …"), so the exact number of a collapsed
colour is one hover away. `×N` needs no new markup: `ManaText` passes a
non-token run through as a span, which `.pctr-pool` keeps tight against the
glyph it multiplies.

**Open mana is filled in** (2026-09-24, report `cf5ce91fdf`). An
opponent's pool only matters when it could be spent against you, and that
is exactly when it is off their own turn: pools empty at the end of every
step, so mana an opponent floats on their own turn is them mid-payment —
bookkeeping — while mana on a seat that is not active is theirs to answer
you with. Checked against the game the report came from (`789a0c98154f`,
229 board states): an opponent's pool was non-empty in 144 of them, and
every one of the 144 was on the tester's turn, never the owner's — Yurlok of
Scorch Thrash handing each player {B}{R}{G} — and the CPUs did spend it in
response (Dihada's pool drops from {R}{R}{B}{B}{G}{G} to {R}{R}{G} at
seq 534 with the tester still active). Outside that kind of deck an XMage CPU
taps as it pays, so an opponent's pool is almost never seen at all; the
rule costs nothing when it doesn't fire. So the chip is **filled** in the
accent (`.pool-open`) — the only solid chip in a seat head, where every
other badge is an outline — when the seat is not you and not active, and
its tooltip says "Open mana: … theirs to spend in response". Your own pool
and the active seat's stay the outlined chip. Nothing animates: a pool
changes on every tap in a ritual or Yurlok game, and a pulse there would be
a flicker.

**Auto-pay only when the choice is forced or indistinguishable**
(owner decision, 2026-09-17; engine pin 2026-09-17m, `docs/engine.md`
"SeatPlayer"): the engine never makes a mana choice for a person that
changes what they have left. Which of three Forests pays {G}, tapping
out, a Forest when the dual could be kept up: paid without a word. Forest
or Island for a generic pip, a rock or a land for {1}, a source with a
side effect (Ancient Tomb), a mana creature, a Powerstone: the engine's
mana prompt, the `mana` decision kind, below. The Vein's sacrifice, a
filter land's cost, a Signet's {1}: never the engine's to pay for a
person (a pilot's seat plans a Signet, `engine.md` "SeatPlayer"). Tapping
sources yourself at priority still comes first, and the prompt never
appears for a payment the pool already covers. ↶ Undo remains the escape
hatch after a cast you didn't mean.

Known: on a Commander board a generic pip with mixed basics up is
ambiguous by this rule, so the prompt is common — which is why it opens
with the seat's suggestion selected and is one Pay (below).

**Paying with several sources** (2026-09-17; one answer and a suggestion
since 2026-10-15, [#84](https://github.com/narfman0/fullpod/issues/84)):
the engine asks for a payment one source at a time (`HumanPlayer`'s pay
loop: a prompt, a source, the next prompt for what is left); the person
answers once. The prompt arrives with the seat's **suggested payment**
already selected (`suggested`: option ids, a floating colour's once per
pip — the seat's `suggest`, `engine.md` "SeatPlayer": the float the cost
can spend first, then `AutoPay`'s pilot choice over the clean sources, a
Signet or a filter land included since the person confirms), the bar
reads "Pay {1}{G} for Grizzly Bears: suggested payment selected — Pay,
or tap to change it · 2 of 2 mana", and **Pay** is lit. Pay sends the
whole selection as one answer, `pay:3,5,9,9` → `choose_action {pay:
[3,5,9,9]}`, which the seat taps one engine round at a time with no
further question: a dual in the plan is tapped for the colour the plan
wants (so no "Choose which mana to produce" question), a Signet's {1}
comes from the land chosen beside it, each floating pip is spent as the
pool button would. A tap the engine no longer allows drops the rest of
the plan and the prompt comes back for what is left, as does a plan that
covers only part of the cost (`AutoPayGameTest`
"aPlanThatUnderpaysComesBackForTheRest"). Without a suggestion (a pip the
planner doesn't model, nothing clean covering the cost) the prompt opens
with nothing selected, as before.

Changing the selection: tapping a source adds it (tap again to remove);
a source with several mana abilities — a shock land's two colours,
Crystal Vein's tap or tap-and-sacrifice — is tappable like any other,
the tap picking the one ability that pays a pip still owed, and the
card's tap-menu ("Several activations on one card") asking which when
more than one kind would, or none; a menu pick joins the selection
rather than answering. The first cut rendered such a source as a pair of
buttons, each of which answered at once and dropped the rest of the
selection — on `fullpod-dev` (298 games, 2026-10-15) half of all prompts
had one, and a payment that began with such a button took two human
rounds on average where a plain tap took one. Floating mana is a **chip**
per colour ("Red 2/3"), on for the pips it spends: tapping it on adds
the pips the cost still wants from it (never more than float), tapping
it off removes them — where a pool button paid one pip per click, and
the tap-your-own-mana-first flow the bar invites was 799 clicks of a
colour over those same games, 231 payments paid entirely that way.

The tally — "2 of 2 mana", a red note naming a pip nothing picked
makes — counts from each option's `produces` ("{G}{G}": what the engine
says tapping it adds, the board's doublers applied; falling back to the
rules text in `detail` for an engine that sends none) and a chip's colour
(`game/manaPay.ts` `producedOf`, approximate on purpose, the engine
judges; `useDecision.test.ts` drives the hook: the suggestion opens
selected and Pay sends it as one answer, a tap adds and removes, a dual's
one fitting colour is picked by the tap and the other through the menu,
a chip spends what is owed). Space pays with the picks, Esc clears them
(then cancels). Only mana the pool can spend on *this* payment is a chip
(`SeatPlayer.spendablePool`): restricted mana ("spend this only to cast
a Dragon spell") only where its condition holds (#52: Mox Jasper's red
for Nogi, a non-Dragon, paid nothing and asked again until the person
gave up). Spending the float is the person's choice, never forced: it is
suggested, and a chip is untickable.

The answer queue this replaces (2026-09-17 to 2026-10-15) sent the first
pick and answered each follow-up prompt from the client while the engine
still offered the queued source, and dropped the queue when it didn't —
on a resume (#51), on a pick the engine refused, and in its first cut on
a board the render happened not to hold (report b3319c8e77, 23
Treasures) — leaving the person to pay the rest a source at a time.
The engine side the queue relied on still holds, and now carries the
plan: `AutoPayGameTest` "aPromptAnsweredWithASourceComesBackForTheRest"
(the second prompt asks for what is left and offers the untapped sources
under the same ids, and stops asking once the rest is forced),
"poolManaOffersEveryFloatingColourNotJustTheExplicitPip",
"leftoverFloatIsOfferedBeforeTheRestIsTappedForYou" (AutoPay's silent
plan never looks at the pool, so once what was left of a cost was payable
by exactly one combination of lands it paid without a word even with mana
floating — report ed184e0607, Selvala's six floated mana — and
`playManaHandling` checks the float before taking that branch), and for
the plan: "aSuggestedPaymentIsOneAnswer", "aPlanTapsEverySourceWithoutA
FurtherPrompt", "aDualInThePlanAsksNoColour",
"floatingManaIsSuggestedFirstAndSpentInThePlan",
"aSuggestionMayIncludeASignetAndPaysItsCostFromTheChosenLand".

## Hints: the engine's own "why" lines (2026-09-18)

In a started game the engine appends dynamic *hints* to a card's rules
(`CardUtil.getCardRulesWithAdditionalInfo`, `PermanentImpl.getRules`)
after a `<br/><hintstart/>` marker: counts an ability depends on
("Cards in your graveyard: 3", "Devotion to white: 0", "Mana you
expended this turn: 2"), conditions ("You control a Desert."), and on
permanents the restrictions and requirements in force — "Can't attack
(Pacifism)", "Can't block", "Goaded by X (must attack)", "Must attack
defender …" — some in a `<font color>` wrapper with an `ICON_RESTRICT` /
`ICON_REQUIRE` / `ICON_GOOD` / `ICON_BAD` prefix. XMage's client shows
them under the card in a smaller font. Passed through as rules they
reached our board as literal text, and every hinted permanent read
"Current rules (modified)" — the engine builds the comparison card
without the game, so it never has hints (`docs/engine-ui-surface.md`).

`pin/2026-09-18h`: the seat splits them (`Fmt.splitRules`): `rules` is
the printed markup, `hints` is `[{text, kind?}]` with the kind from the
icon (`restrict`, `require`, `good`, `bad`, `room_current`, `room_next`),
on every card the board carries — hand, battlefield, graveyard, exile,
piles — and `modified` compares the rules alone. The card sheet and the
hover peek show hints as a muted block under the rules, restrictions and
"bad" in the red tone, requirements and "good" in the green; the pilots
get them in the card's flags ("Pacified Bear 2/2 [p8, Can't attack
(Pacifism)]") — the count the model would otherwise work out, and the
restriction it can't see in printed text. The goldens treat `hints` like
`rules`: engine wording, not compared. This is the engine's own partial
answer to "why won't it light"; the derived reason ("Why a card is
unlit") renders right beside it.

## Why a card is unlit (2026-09-19)

A card that isn't lit says why, under its rules: "Can't activate now:
can't pay: discard a creature card". The seat derives the line at every
priority window and hangs it on the card as `not_playable: {reason,
ability?}` (`docs/engine.md` "Why an unlit card is unlit" — the engine
states no reason of its own). The card sheet and the hover peek are the
same component, so both show it; it is a reading in the red tone under
the rules and never a control — nothing to click, and a card with a
reason is a card the window does not offer. When the object has several
abilities (or a split card two halves) the `ability` it belongs to is
named after it in the muted tone. A commander waiting in the command zone
carries it too, on its `commanders` entry, with the tax already inside
the cost the line names. The pilots get the same text in the card's flags
("Survival of the Fittest [p9, can't activate now: can't pay: discard a
creature card]"), the commander included — the seat line renders it as a
card now rather than dumping the record.

## Convoke and delve: the engine's "Special" answer (2026-09-18)

Convoke, delve, improvise and assist are *special actions* in XMage:
each round of a payment registers one for the spell, and the Swing
client's mana prompt reaches it through a "Special" button whose answer
is the string `special`. The seat's prompt offered sources and pool mana
only, so no seat at a table could pay them — a lit convoke spell
dead-ended at Cancel (`docs/engine-ui-surface.md`).

`pin/2026-09-18g`: the mana prompt carries one `special` choice per
action the seat controls, named from its keyword ("Convoke", "Delve")
with the reminder text as the option's `detail`, and so does a priority
window for the rare priority-window actions (Channel, Quenchable Fire).
On the board it is a plain button beside Cancel in the mana action bar —
there is no card to tap for it. Answering it runs the engine's own
follow-up: convoke asks which creatures to tap and delve which graveyard
cards to exile, each as a several-targets prompt of up to N picks
("Several targets" above). Convoke tapped one creature per action until
XMage 1.4.63 (2026-11-26); since then one Convoke takes as many as the
person picks, offers only creatures that can still pay for something
alongside those already picked, ends by itself at the last one, and is
offered again on the mana prompt for what is still owed.

**Any order pays** (fullpod #106, `docs/engine-fork.md` "Special
payments in any order"). Paying a cost is in any order (CR 601.2h), so
Delve, then the lands, works as well as the lands, then Delve: after a
delve every source stays on the prompt. After a Convoke or Improvise the
sources whose only cost is tapping themselves (or paying life) — lands,
mana creatures that weren't tapped for the convoke — stay too; what drops
out is a source with any other cost (a Signet's {1}, a sacrifice), which
could spend what the convoke just tapped. The prompt says so as its
`note` while Convoke or Improvise is on offer ("Once Convoke is used,
only sources that just tap can pay the rest (no Signets or
sacrifices)."), shown in the action bar and in the pilots' prompt; a
mana prompt with only Delve on offer has no note. Until
`pin/2026-12-11b` XMage refused every mana ability once any special payment
was used, so a delve first left the rest unpayable and Cancel the only
exit (XMage's own client still does). A person's seat is always asked while a
special payment exists — the payment is theirs to choose, so `AutoPay`'s
silent path steps aside and nothing is cancelled for want of a source —
and a pilot's mana prompt with a special choice is a model call rather
than the routine "no".

## Prompts name their source (2026-09-18)

The engine sends every ask and target prompt with a second line, the
*source's* log name ("Soul's Attendant [a3f]" — `MessageToClient`, in
`options["secondMessage"]`), which XMage's feedback panel shows under
the question in a smaller font. The seat dropped it, and a target's own
message never names its source ("Select a creature to destroy"), so with
two triggers on the stack nothing said which was asking, and a "use this
ability?" that didn't name its card in the text was a guess from the log
(`docs/engine-ui-surface.md`).

`pin/2026-09-18n`: `source: {name, id?}` on `GAME_ASK` and `GAME_TARGET`
— the id resolved from the ref's three hex digits through the short-id
registry (`Views.byLogRef`); `decision_meta` passes it. The action bar
(targets) and the button panel (asks) append "— <name>" as a `NameLink`
that opens the live card when it is on the board and the printed card
otherwise; the stack item with that id gets a green outline
(`.stack-asking`) while the question is open — the "stack items glow
their targets" gap, in the other direction. The pilots' question reads
"Soul's Attendant asks: Gain 1 life?".

## List questions: cards behind the items, the engine's order, a filter (2026-09-18)

`CHOOSE_CHOICE` is the engine's generic list question — a colour, a
creature type, which replacement effect first, "which mode" — and the
board rendered each item as a bare button (`docs/engine-ui-surface.md`).
The Swing dialog has more, and `pin/2026-09-18o` carries it:

- An item's **card** (`Choice.hintData`): the replacement-effect
  question sets each effect's source, a dungeon room its card. The item
  gets `card` (a name) or `id` (a short id, for a game object), and the
  bridge builds a `ref` of kind `choice` from it, so the button opens the
  card on hover / hold like any option ("Decision options link to cards").
- The engine's **order** (`sortData` → `sort`): `options_for` sorts by
  it when any item has one; ties keep the list order.
- **`searchable`** when the choice allows search and the list is longer
  than twelve — a creature type is ~300 items. The button panel shows a
  filter box (cleared with each new decision; the Pass stays visible),
  and an answer can be the item's text: `txt:Elf` → `{"text": "Elf"}`,
  which `choose_action` already took. The pilots' prompt lists the first
  twelve as options and the rest by name with "txt:<exact name> for any
  of: …", and `legal()` accepts a `txt:` that matches an item.
- The engine's `sub_message`, after the question.

## "Always answer this the same way": remembered answers (2026-09-19)

A Soul's Attendant asks "you may gain 1 life?" on every creature that
enters; a may-trigger asks every upkeep. XMage's own client answers those
for you once you say so, and the engine keeps three memories per player
per game — which the seat carried none of (`docs/engine-ui-surface.md`,
the engine-UI sweep). Now it does, and the memory stays the engine's:
the seat stores nothing, and a resumed game replays a remembered answer
as the engine's own non-question (`pin/2026-09-19e`; `docs/engine.md`
"Remembered answers").

**The gesture** is the one Pass already has. On a Yes/No panel whose
question carries both of the engine's keys (`original_id`, the ability
that asked, and `auto_answer_text`, the question with the asking card's
name as `{this}`), a hold — or right-click, or a phone long-press —
opens a menu in the buttons' place: **Always yes for this Soul's
Attendant** (that copy: the engine keys the memory by the asking
ability, so a second Attendant is still asked once of its own) and
**Always yes for this question** (whatever asks it). The mulligan is the
one ask nothing sources, so its only key would be its own text — it gets
no menu. A tap still answers, the labels are the engine's
own where it gave them (Food / Treasure), and the menu closes with the
question. The answer goes as `always:yes` / `always:no:text`, which
`action_args_for` turns into `{"choice": "yes", "remember": "ability"}`.

**The log says it once**: "Yes (remembered)" — or "(remembered for this
question)" — on the answer that was given. Every answer the engine gives
afterwards is its own non-question and reaches no log, which is the
point; the game record, the replay and the resume all agree because the
engine, not the client, is what stopped asking.

**Forget answers** appears in the game header, beside Settings, once
there is something to forget — read off the stream like everything else
(an answer logged "(remembered)" with no "Forgot…" after it; the memory
itself is the engine's). One tap sends `{"type": "forget_answers"}`, the
driver sends the engine's three reset actions for that seat, and the
stream says "Forgot the remembered answers" so the log shows where the
questions came back.

**A pilot keeps its own map** (`pilot.py`): a confirm with a key offers
the model `always:yes` / `always:no` beside `yes` / `no`, and `routine`
answers a remembered question with no model call at all — the same
keying as the engine's (`answer_key`), a map per pilot rather than a
memory in the engine, so a seat nobody sits in keeps its policy where
its other policy is.

Trigger order and the replacement-effect order are remembered by the
engine too (`remember: "first" | "last" | "answer"` on `choose_action`);
the board has no gesture for either yet: the trigger prompt's
"Auto-order" orders the run in the engine's order (`remember: "rest"`,
"Trigger order: Auto-order") and the replacement question is rare. Both
wait for a report to ask.

## Two-way questions keep their labels (2026-09-16)

Tireless Provisioner's landfall ("create a Food or a Treasure") reached
the board as Yes / No. XMage asks through `chooseUse(trueText, falseText)`
and ships the labels as `UI.left.btn.text` / `UI.right.btn.text`; the
renderer publishes them as `yes_text` / `no_text`, and `options_for` uses them as
the button labels. Ids stay `yes` / `no`: pilots, replays and the golden
fixtures are untouched. `confirm` is a button panel, never the on-board
pass button, so a labelled answer can't be mistaken for "pass"; Space
(below) declines only a plain Yes / No.

## Decisions the board couldn't answer (2026-09-16)

Two of the first friend reports were decision kinds the client had no
answer for — the same shape as Crystal Vein: an engine question that
`options_for` turned into "Pass / decline" the engine then rejected, and
the player was re-asked until they hit Undo.

- **`multi_amount`** (Selvala, Heart of the Wilds: "Distribute mana among
  colors"): now its own decision kind. `decision_meta` carries `items`
  (description, min, max, default) and `total_min` / `total_max`; the
  button panel shows one stepper per item and a Confirm that unlocks when
  the total is in range, answering `amts:a,b,c` → `{"amounts": [...]}`.
  `options_for` also offers the quick answers a tap or a pilot can take —
  "All 3 → Green" for each item that can hold the whole total, and "Use
  the defaults". No pass: the engine has no cancel for this question.
- **Ability picker cancel** (Terramorphic Expanse): the "no" on a
  `GAME_CHOOSE_ABILITY` is labelled **Cancel** and the fork sends a null
  ability, which is XMage's own back-out — activation dropped, nothing
  tapped.
- A decision sent while the socket is reconnecting used to throw and
  vanish; `sendDecision` now refuses and the action bar says "Not
  connected right now — your answer wasn't sent", with the decision
  still pending.

**The audit** (2026-09-16), every question the engine can ask versus
what the board offers and what the engine accepts back — the rule is that
each row has a real answer and, where the engine allows one, a real
cancel; nothing is offered that the engine rejects:

| Engine question → `response_type` | Board kind | Answers offered (id) | Cancel |
|---|---|---|---|
| `GAME_ASK` boolean | confirm | Yes / No, or the engine's labels (`yes` / `no`) | — (the No) |
| `GAME_SELECT` select | priority / attackers / blockers | tap a card (`idx:N`), `atk:…`, `blk:…` | Pass / No attacks / No blocks (`no`) |
| `GAME_SELECT` boolean (nothing to play) | confirm | **Pass only** (`no`) — "Yes" re-asked | — |
| `GAME_PLAY_MANA` select | mana | tap sources and chips, then Pay (`pay:3,5,9,9`, the whole selection; a lone `idx:N` still taps one) | Cancel (`no`) |
| `GAME_PLAY_MANA` boolean (no source) | mana | **Cancel only** (`no`) — "Yes" was invalid | — |
| `GAME_TARGET` index | target | tap a permanent / player (`idx:N`) | Cancel (`no`) when not `required` |
| `GAME_CHOOSE_ABILITY` index | choice | buttons (`idx:N`) | **Cancel** (`no` → null ability, fork) |
| `GAME_CHOOSE_CHOICE` index | choice | buttons (`idx:N`) | the engine's own Cancel entry when it lists one — **no added Pass** (rejected) |
| `GAME_CHOOSE_PILE` pile | pile | **Pile 1 / Pile 2 by card names** (`pile:N`) — was unanswerable | — |
| `GAME_GET_AMOUNT` amount | amount | min / mid / max buttons **+ a number input** (`amt:N`) | — |
| `GAME_GET_MULTI_AMOUNT` multi_amount | multi_amount | steppers + quick "All N → X" (`amts:…`) | — (engine has none) |

Space on the keyboard passes the empty window's lone Pass like a plain No.

## Several targets: what is chosen, and Done (2026-09-18)

The engine asks for several targets one pick at a time — "Select
creatures (selected 1 of 2)" comes round after each — and each round
carries what is picked so far (`chosenTargets`) and, once the minimum is
met, a right button that reads **Done**. The seat dropped both
(`docs/engine-ui-surface.md`), so the board showed the second round like
the first and labelled the engine's Done "Cancel" — it worked (the `no`
keeps the picks), it just read as backing out.

`pin/2026-09-18f`: a `GAME_TARGET` carries `chosen` (short ids) and
`done_text`; `decision_meta` passes both. The picks stay marked
`selected` on the board while the next is asked; the action bar counts
them ("1 chosen — Done keeps them") and its button is the engine's own
label, primary, once anything is chosen — "Cancel" stays for a first
round that can be declined. A permanent target's `possibleTargets` leaves
the chosen ones out, so they aren't re-offered; a card search's can be,
and then the option says "(chosen — pick again to remove)", which is the
engine's rule (`HumanPlayer.choose`: picking a chosen target removes it).
Ids are unchanged: the pilots see "(already chosen: p122; no = Done)" in
the prompt and answer `no` as before.

**Done is said once** (`pin/2026-11-27`, #95). A pick of "up to N" ended
with Done short of N used to come straight back, the same prompt with
the same picks, and a second Done ended it: XMage's target loops
(`TargetImpl.chooseTarget` and `choose`) take false from the player as
"done" and true as "one more picked, ask again", while `HumanPlayer`
loops until Done itself and answers true, so the loop called it once
more. It was in every release the fork has sat on, and unreported until
1.4.63 made Convoke a several-creatures pick, where paying part of a cost
is a Done short of the maximum. `SeatPlayer` remembers the target a call
ended on that way and its picks, and answers the loop's immediate second
call with false without asking anyone; the memory is dropped at the next
question of any kind. The seat module's own change, `TargetImpl`
untouched (`MultiTargetPromptTest`, and `SpecialManaActionTest` for a
partial delve and convoke).

**The zone sheet stays open across the rounds** (2026-10-01, report
`b93415d5ba`: "When paying for a spell with Delve the graveyard closes
itself each time you select a card from it"). A tap in a zone sheet
(`ZoneViewer`) used to answer and close it — right for a one-card answer,
but a four-card delve is four rounds, so it was four trips into the
graveyard. `GameView` now hands `Table` (and `HandDock`, for its
whole-hand sheet) a `Continuing` — the seat and zone a several-targets
prompt picks from, the picks so far, and the button that ends it — when
the pending decision is a `target` (not a divide) whose `search_zone` is
`graveyard`, `exile` or `hand` (not `hidden`, the library search), every
offered card sits in that one seat's zone, and it asks for several: a
pick is already `chosen`, or the message has XMage's "(selected N",
which it writes only for a target whose maximum isn't one
(`TargetImpl.getMessage`). The engine's `done_text` alone does not
count: `HumanPlayer` labels the right button "Done" on any round whose
picks meet the minimum, so a one-card "up to one" target carries it
before its first pick. `continuingFor` (`web/src/game/continuing.ts`)
is that rule, and its tests hold each case (`docs/web-tests.md`). A
tap in the sheet that prompt asks from answers and leaves the sheet
open; the picks show `selected` in it as each next round arrives, and the
sheet's head carries the count and the action bar's button — "Cancel"
before a pick, the engine's "Done" (primary) after — which answers `no`
and closes it. A one-card answer (Regrowth) still closes on the tap, and
so does a tap in any other sheet. A tap that opens a card's menu
(`Handlers.opensMenu`, the same test `useDecision.onTap` makes) never
closes the sheet, since the menu hangs off the card in it.

The sheet closes itself once the question moves on (`useSheetHold`): a
different decision arriving closes it at once; nothing pending — which
is also what the gap between a pick and the next round looks like —
closes it after `NEXT_ROUND_MS` (1.5 s) unless the next round comes
first. That covers Done from the action bar or Space, Cancel, and the
last pick of a delve, after which the engine casts the spell. A sheet
opened with nothing asked from it is never closed this way: it closes on
Close, Escape or the backdrop, as before.

## Dividing damage: what each target takes (2026-09-24)

A divided effect (Inferno Titan's "3 damage divided as you choose among
one, two, or three targets"; counters distributed the same way) is the
engine's own target loop (`HumanPlayer.chooseTargetAmount`): targets are
picked one round at a time, and Done hands the division to the rules —
one target takes the whole amount, as many targets as the amount take 1
each, anything between is a `multi_amount` question (the steppers) next.
Rule 601.2d makes each target a *different* object that gets at least 1,
so a chosen creature leaves the list. The engine's prompt says none of
that ("Select targets (selected 1 of 3, min 1) to divide 3 damage"), and
a player who wanted all 3 on one creature read the vanished option as
"the game won't let me" (report `1b5b03b189`).

`bridge_protocol.divide_prompt` recognises that prompt and puts `divide`
on the decision — the total, damage or counters, the most targets, the
picks by name (from the stack item holding them, P/T and owner trimmed)
and a sentence. The action bar reads the sentence in place of the
engine's text, and the LLM pilots get the same line in their question:

- no pick yet: "Divide 3 damage among up to three different targets:
  pick one and it takes all 3, or pick more to split it."
- one: "Gadrak, the Crown-Scourge takes all 3 — Done, or pick another
  target to split it."
- several: "… and … split 3 damage — Done, then choose how much each
  takes; or pick another target."

Option ids are unchanged (Done is still `no`).

A chosen target can be taken back: the engine's loop treats a re-pick
as "remove", and the seat offers every pick again, flagged `chosen`
(`pin/2026-10-01a`, [#34](https://github.com/narfman0/fullpod/issues/34);
a permanent's `possibleTargets` leaves the picked out, and the seat used
to answer only from that list). The board's tap on a chosen card and
the pilots' "(chosen — pick again to remove)" label were already there
for a card search's picks; every several-targets prompt now has them.

## Keyboard (2026-09-16)

Desktop play was all mouse. Keys follow Arena where the board has the
same control (Space = the pass / OK button, Z = undo, Esc backs out);
`shortcuts.tsx` turns a key into the same `answer()` a button would call,
so a key can never do what a tap couldn't. "Keys" in the header (hidden
on phones) and `?` open the cheat sheet.

| Key | Does |
|---|---|
| Space | pass priority · no attacks / no blocks · declare the picked attackers or blocks · pay with the picked mana sources · No to a plain Yes / No |
| Esc | close an open card menu · cancel a target / mana prompt · clear picked attackers / blocks / mana sources (sheets take Esc first) |
| 1–9 | the Nth button of a button-panel question (choice, confirm, amount, pile, ability picker), or the Nth item of an open card menu |
| Shift+1–9 | hold: peek at the Nth opponent tile's board, left to right; released: back to the table ("Peek" above) |
| ← → (hand dock tabbed to) | move the lift along the fan · Enter plays the lifted card |
| ← ↑ → ↓ | hold: peek at that seat's board (left / far / right opponent — one opponent is wherever you point, the far seat only exists with three — ↓ yours), released: back to the table · tap: focus it like tapping the tile; the same arrow again, or Esc with nothing of the decision to back out of, is "← Table" |
| U / Z | undo to the start of this turn |
| F | full control ↔ smart stops |
| ? | the cheat sheet |
| Replay: Space, ← / → | play / pause, step |

Guards: nothing fires while a text field or a sheet has focus (sheets
own Esc), Esc closes an open card menu before it means anything else
(only the menu — the targets or mana sources picked under it stay
picked) and Space belongs to the menu's focused item while it is open,
the hand dock keeps `←` / `→` and `Enter` for its own fan when
it was tabbed to (it stops them at the React root, below the window
listener; a click on a card focuses the row too, and there the arrows
stay the seat peek's; Space, Esc and `1`–`9` still belong to the
decision), modifier combos are left to the browser, and Space and the
arrows ignore a held key (`repeat`) — an arrow's hold is tracked from
its first keydown to its keyup — by `code`, so a Shift let go before the
digit still ends on the right key (a window blur mid-hold counts as the
release, or the peek would stick) — and Space any decision younger than 300 ms
(`SPACE_GRACE_MS`) — a double tap on the previous prompt must not pass
the next one. Not mapped, on purpose: Arena's Enter / Shift+Enter
(pass the turn) — smart stops already skip the routine windows, and
"pass until a chosen window" is the held Pass button's menu ("Hold
Pass" below), a pick rather than a key; Q (tap all lands) — tapping a
source is one click now (above).

## One control per button: hover, hold, right-click to read (2026-09-17)

Asked by the user: a card option was a big button with a small link inside
it that opened the card sheet, "two controls in one button is easy to
mis-tap". The rule now, the same for an option button as for a card on
the board or in hand:

- **The press is only ever the action.** `OptionButton` is a single
  control on `useLongPress`, like `.bcard`: a short press answers; a hold
  (~450 ms, no movement) opens the reader sheet instead and releasing
  does not answer; right-click opens the sheet. A hold on a button with
  no card behind it (Yes / No, a mode) is just a slow tap — the hook only
  arms its timer when there is something to hold for. Keyboard activation
  (Enter/Space, a `click` with `detail === 0`) answers; `1`–`9` unchanged.
  The buttons carry `user-select: none` and `-webkit-touch-callout: none`
  and the hook cancels `contextmenu`, so the hold never becomes a text
  selection, a callout or Android's context menu.
- **Desktop hovers.** `CardPeek.tsx`: a mouse resting on an option, a
  board or hand card, a command-zone slot, a card in a zone viewer or a
  card mention in the prompt/log shows the card's detail beside it after
  180 ms — the sheet's body (`CardDetail`, shared with `CardSheet`; its
  image is the board's own, chosen printing included — `docs/decks.md`
  "Printings", 2026-09-20) in a
  fixed box with no backdrop and `pointer-events: none`, placed right of
  the element, else left, else above, else below, always inside the
  viewport. It closes on leave, on any pointerdown (the click is the
  action; a hold becomes the sheet), on scroll, and when its anchor leaves
  the DOM (the option was answered). Keyboard focus (`:focus-visible`)
  peeks too, so tabbing through options reads them. Nothing peeks while
  the reader sheet is open (`openSheet` closes the peek, the render
  guards on `!sheet`).
- **A phone never peeks**, and it took three gates: `pointerType ===
  "mouse"`, `(hover: hover)`, and no touch in the last second. The first
  alone failed in the headless check — after a tap plays a land the hand
  shifts, and Chrome's post-layout hover update fires `pointerenter` *as
  a mouse* on the card that slid under the last touch point, so a peek
  appeared on a phone after every play. The media query is the real
  gate; the touch-quiet window covers a laptop with a touchscreen, where
  `hover: hover` is true.
- **Plumbing.** `Handlers.peek` / `MentionContext.peek` carry
  `usePeek().bind`, which returns the enter/leave/focus/blur props;
  `withPeek` merges them with the press props (both want `pointerleave`).
  The replay wires the same hook, so scrubbing a game reads the same way.

## The command zone (2026-09-17)

Asked for by the user: "in my battlefield I want to see my commander card
somewhere, like how normal boards are". Until now the commander was only
the `★ Name` line in the seat header and the engine sent names.

- **Engine** (`Views.commandZone`, pin `2026-09-17b`): a seat's `commanders`
  are the player's commanders for the whole game — sourced from
  `game.getCommandersIds`, because the engine keeps a command-zone object
  only while the card is physically there, so a view alone forgets a
  commander that is out — each as a card: `id` (the short id it keeps as
  a permanent, so a cast option's ref finds it wherever it is), `name`,
  `mana_cost`, `rules`, `power`/`toughness`, `zone` (`command`,
  `battlefield`, `graveyard`, `exile`, `hand`, `library`, `stack`),
  `cast_count` and `tax` (`CommanderPlaysCountWatcher`; {2} per cast from
  the zone), and `damage_dealt` by player name (`CommanderInfoWatcher`; 21
  is lethal). Casting from the command zone is offered as a `cast` with
  `from: "command"` and the card's cost, not as an "activate". Older
  records carry names only and get no slot.
- **Client** (`Board.tsx` `CommandSlot`): a slot per commander at the head
  of every seat's zone strip, before GY/EX — the card's art, `CMD` under
  it, the tax as `+N` in a corner and the highest commander damage dealt
  as `⚔N`; the title holds the long form. In the zone it behaves like any
  card: it glows and taps to cast when the decision offers it (the ref's
  id is the slot's id; `byId` includes commanders), and a hold opens the
  sheet. Once cast it stays as a dimmed marker with the zone it went to
  (`BF`, `GY`, …) — the live card is on the battlefield, tappable there.
  The focus view has a "Command zone" row above the battlefield at small
  card size. Card data for commanders is fetched with the board's.
- Harness: 99 Forests + Marwyn — the cast is offered from the command zone,
  happens, and the board then shows `zone: battlefield`, `cast_count: 1`,
  `tax: 2` under the same id.

## Emblems and dungeons (2026-09-18)

`PlayerView.commandList` holds every command-zone object and the seat
rendered commanders only (`docs/engine-ui-surface.md`). A planeswalker's
emblem is a permanent rule of the game with no card on the board to
read it from — the log said it once; a dungeon's current room is
something the person had to remember; an emblem with an activated
ability was a playable no view could find.

`pin/2026-09-18m`: `command_zone: [{kind, id, name, rules, hints}]` on
every player (`emblem`, `dungeon`, `plane`), after `commanders`; the
seat's `findCardView` knows them, so an emblem's ability is an
`activate` with a ref. `EmblemSlot` draws each as a text tile in the
command-zone strip beside the commander slots (there is no printed
card), labelled EMBLEM / DUNGEON / PLANE; hold or right-click reads the
rules in the sheet, a tap plays it when it glows. A dungeon's current
room comes as a `room_current` hint and the rooms you can go to next as
`room_next` hints, each the room's name, with the markers the engine
writes into the rules taken off them (#101; before, `ICON_DUNGEON_ROOM_…`
was printed at the front of two or three rules and the tile said only
"Undercity / DUNGEON"). The tile shows the current room under the
dungeon's name; the sheet lists the rooms as rules and the hints under
them. Venture's fork is a `confirm` whose two options are room names:
the question names the dungeon ("Choose which room of Undercity to go
to"), `source` is the dungeon's tile, and each option's `detail` is its
room's text, shown under the name on the button (`AnswerDetail` — only a
yes/no option shows its detail there; elsewhere it is the tooltip). The
command-zone slots — commanders in the zone, and these — are on-board
controls now (`useDecision`'s visible ids), so a commander cast is a tap
on its slot rather than a button; a public library top has no slot yet
and stays a button. The pilots get "emblem Ajani's emblem (Creatures
you control get +2/+2.)" on the player's head line.

## Compact seat tiles (2026-09-17)

At 390 px with three opponents a ring tile is ~118 px wide (102 inside).
Before: the commander name wrapped the header to four or five lines, and
the command/GY/EX strip alone (38 + 32 + 32 px and gaps) was wider than
the tile, so the miniature battlefield beside it was squeezed to nothing —
the ring took half the screen and showed no boards.

- **Header**: name and life are one non-wrapping unit (`.seat-id`; the
  name gives way with an ellipsis — AI seats are named after their
  commander, so the start is the useful part). The commander line and the
  counts are separate spans of `.counts`, one row where there is room,
  otherwise the counts on their own row; neither wraps (ellipsis), and
  `library` reads `lib` in a compact tile. Pills (commander damage, poison,
  turn) wrap under the name.
- **Compact tiles** are a container query on `.ring .seat` (≤ 230 px),
  keyed to the tile's own width rather than the viewport: three tiles on a
  portrait phone, two on a small one, and the edge columns of a landscape
  phone all qualify. In a compact tile the ⤢ hint goes (the whole tile
  focuses on tap) and its 22 px come back, pills shrink, and the
  command/GY/EX strip moves under the miniature battlefield at the mini's
  thumb size (30 × 42), wrapping when partners make it four slots. The
  mini's thumb cap is measured to its two lines ("Table layout"), so the
  "+N" always shares the last line instead of taking one of its own.
- Verified in a throwaway harness (the table with a fake four-seat board,
  headless Firefox) at 390, 360, 844 × 390 and 1440 px: with three
  opponents the ring is ~290 of 844 px and every mini board is visible.

## The seat tile's table state: monarch, initiative, designations, land drops, out (2026-09-18)

`PlayerView` carries these and the seat dropped them
(`docs/engine-ui-surface.md`); `pin/2026-09-18i` puts them on every
player of every board: `monarch` and `initiative` (both change hands on
combat damage — the only trace before was a log line), `designations`
(the city's blessing), `land_drops {used, per_turn}` on every seat at
every window (the old `land_drops_used` came only on your own main
phase), and `out` for a seat that has lost or left (`hasLeft` from the
view, `hasLost` from the game's player). Chips in the seat line beside
the counters, same `pctr` styling: 👑 monarch, 🗡 initiative, ✦ a
designation by name, ⌂ used/per_turn on the active seat when the
allowance is more than one (Azusa, Exploration — a plain "1 of 1" says
nothing the land in hand doesn't). `out` greys the name and life and
badges the tile; `seat.out` still drives what a knocked-out *person*
sees where their decisions were. The pilots' head line gets "the
monarch" / "has the initiative" / "OUT of the game", and their own land
drops on their turn.

## Commander damage taken (2026-09-17)

The engine sends damage *dealt* per commander (`damage_dealt`, keyed by the
victim's engine username — the stream's rewrite changes strings, not keys,
so the client turns it into a seat id through `seat_users`, "Seats are
ids"); the number a player watches is the one on their own head, so the
client inverts it (`Board.tsx` `commanderDamageTaken`) into damage *taken*
per source and shows it on every seat header beside life: one pill per
source, `⚔ N Name` (the legend's short name, before the comma), red like
life and filled at 21, highest first; the title carries the controller and
the full name. Compact ring tiles drop the name (the tooltip keeps it; your
own board and the focus view show it). The command zone slot keeps its
`⚔N` dealt. Replays get it for free (same `Table`).

## Playmats (2026-09-18)

Every board used to be the same felt (`var(--surface)`). Now each seat has
a mat: a **style, not an image** — a named felt painted from CSS tokens
(`web/src/mats.ts`: base and highlight tones, a border, and an SVG-noise
grain drawn inline), so nothing is bundled that we don't own. Eleven felts:
four neutrals (felt — the surface as it was —, slate, walnut, midnight),
one per colour (ivory, ocean, onyx, ember, forest), gold for a multicolour
deck and steel for a colourless one. All of them are dark enough that the
ink, the accent glows (`.active`, `.targetable`, `.actionable`) and the
pills read on every one; checked at 390 and 1440.

**Commander art** (owner decision, 2026-09-18) is the one option that puts
a picture on the table: the art crop of the player's commander, laid under
the cards, darkened by a gradient so everything above it still reads. It is
the same Scryfall image the command zone shows — `artCrop()` rewrites the
card image URL's `normal` path segment to `art_crop`, one CDN path per
print — hotlinked at runtime like every other card image, never fetched
for the mat on its own, and on your own board it follows your chosen
printing. Legal posture unchanged (`AGENTS.md` bright lines: no bundled
art); decorative use of card art is a step past "the cards in play", which
the owner weighed and took. Text-only mode keeps working: a background
image that doesn't load leaves the felt alone.

**Whose mat, who sees it.** The choice is the player's, per account, not
per browser: `UserStore.set_mats` / `POST /api/me/mats` / `Me.mats` —
`{default, by_commander: {key: choice}, share}` (at most 200 commanders,
`models.MAX_MATS`), a choice being `{style:
<felt id> | "auto", art: bool}` (`mats.normalize_prefs`; `auto` = the
felt of the commander's colour identity). The `by_commander` key is the
commander's name, partners both names sorted (`commander_key`). Set on the
account page (`MatPicker.tsx`): the default as a row of named swatches, the
art and "Others see my mat" boxes, and a row per distinct commander across
the decks you own. `share: false` keeps the mat to yourself: opponents get
the plain felt for your board. The viewer's side is per browser, with the
other conveniences in `settings.ts`: "Show opponents' mats" (on by
default) off is the plain felt for everyone but you.

**Resolved once, on the stream.** The driver resolves each seat's mat at
`seat.joined` (`xmage_game._announce_seats` → `mats.seat_mat`: the choice
for the commander(s) on the deck's `SB:` lines, else the default, `auto`
made concrete from the card index's colour identity; an AI seat gets the
auto felt, never art; a private one gets no `mat` at all), so every viewer
and every replay shows the table as it was. The client reads it back off
the record (`mats.seatMats`, keyed by the seat's display name — the board
names players by label) and hands `Table` a `matFor(player)`; a board
element gets the tokens inline (`--mat-bg`, `--mat-line`, `--mat-art`)
and `board.css` paints the felt from them, the art as a pseudo-element
behind the children (`isolation: isolate` + `z-index: -1`, so nothing is
clipped and the felt stays under it). The host's preferences reach the
driver as `host_mats` (from their account at `POST /api/games` and a
table's start), a guest's on the guest record (`mats`). Nothing in the
engine or the protocol changed; a resume keeps the mats it recorded.

Not done: image mats (a player's own upload) — the choice shape leaves
room for a `kind`, and the IP burden of an upload is the uploader's, but
hosting and re-serving one to opponents needs limits, storage and a way to
remove it. A CC0 texture (ambientCG, Poly Haven) under the tint is the
cheap upgrade if the gradients look flat.

## Seats are ids (2026-09-29)

A seat is identified by its stream seat id — `You`, `P2`, `AI-1` — never by
the name a person reads. The board names a player by label (the stream's
rewrite puts the label where the engine username was), and a label is a
display string: nothing but `unique_labels` keeps two from being equal, and
a record from before that (report `fe89b4428f`: two seats called "Skrelv,
Defector Mite (CPU)") keeps its duplicates forever. So the server carries
the id beside every name the client has to tell seats apart by:

- `board.state`: each board player gets `seat` (`seat_loop.emit_board`,
  from `XMageGame.seat_of_user`, engine username → seat id).
- `decision.requested`: a player target's `ref.seat`, and a player
  defender's `seat` at a pod's attack (`seat_loop.with_seats`), beside the
  label in `ref.player` / `name`.
- `game.created` (and each `game.resumed`, whose usernames are new):
  `seat_users`, seat id → engine username, for what the engine keys by
  username and the rewrite cannot reach — `damage_dealt`'s keys.

The client keys on `seatKey(p)` (`web/src/seats.ts`): the ring's and the
rail's React keys, `focus`, the zone viewer's player, `playerTargets` (the
map a target or a defender is answered from — it used to keep the *last*
option with a given label, leaving the other unreachable), the life tick,
mats (`seatMats`, straight from `seat.joined`'s own seat), commander damage
taken, and the keyboard's ring (`shortcuts.tsx`). `useGameRecord` no longer
re-maps board names through `display`: the server already did.

An older record has no `seat` on its boards and options. `seatedBoard`
gives each player the seat its label belongs to (`seat_labels` inverted),
and a second player with the same label a key of its own (`AI-1#2`), so
the replay of a record with duplicate labels shows every board once; the
second seat's mat is not found by that key and it shows the plain felt.
Options fall back to the same label → seat join.

The tests hold it against two seats called "Skrelv, Defector Mite (CPU)"
(`docs/web-tests.md`): `Board.test.tsx` renders two ring tiles with no
repeated React key, focuses the tile that was tapped, opens the focused
board with the other on the rail, and puts commander damage on the seat
whose username took it; `useDecision.test.ts` keeps both player targets;
`seats.test.ts` seats an older record's labels-only board as three
players and joins usernames through `seat_users`. On the server,
`test_xmage_finish.py` holds `seat` on each board player and player
option, and `test_seat_assembly.py` holds `seat_users` on `game.created`.

Still by label, and not identity: the motion anchors (`data-seat`,
`data-zone="battlefield:<name>"` — a move or an attack names its player by
label), the "is this card mine" printing choice (`useCardReader`, a card's
`owner`), and the stack's owner tag. A collision there misplaces an
animation or a printing, never an answer.

## Known gaps

- Landscape under 560 px wide (an old small phone) gets the portrait
  layout in a ~320 px tall viewport; nobody has looked.
- Activated abilities on a permanent ask "play land or activate?" as a
  button panel; a tap-menu on the card would be nicer (the same panel
  picks between a source's mana abilities).
- Control changes highlight the log line but don't toast.
- Stack items don't yet glow their targets on the board.
- Motion covers zone moves, attacks, life; damage landing on a creature
  and untap-step sweeps have no motion of their own yet.
- Tapping a board card doesn't scroll the log to its last mention.
- Closed zones come from the engine sorted by name, so graveyard order is
  unavailable, and exile is flat rather than grouped into XMage's named
  exile windows. Both are engine-side changes (`Views`) if they ever matter.
- `engine.message` could be pre-split server-side into `{text, refs}` so
  replays/headless clients and the LLM prompt agree on what a mention is,
  instead of the client regexing `Name [id]`.
