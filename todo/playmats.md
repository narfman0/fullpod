# Playmats: a styled mat behind each player's board — your own by default, one per commander, shown to opponents unless you say not to

Every board on the table is the same felt: `.my-board`, `.seat`, `.focus-board`
are `var(--surface)` boxes (`board.css`). Owner (2026-09-17): "make
selectable, styled mats. each player should be able to choose their own
background, which opponents could optionally see (by default, but could be
disabled in player settings), and each player can set their own
mat/background/theme. each player can customize their default mat/background,
and set a per-commander mat/background."

What a mat is: a **style, not an image** — a named set of CSS tokens (felt
colour/gradient, border and glow colour, maybe a subtle pattern in CSS or
inline SVG) so nothing is bundled that we don't own (`AGENTS.md` legal
bright lines: no card art, no WotC marks). A dozen or so mats to start,
one file (`web/src/mats.ts`: id, name, tokens), rendered as `data-mat="<id>"`
on the board element and tokens keyed on it — the way `data-tap` works.
Something like five colour-identity felts plus a few neutrals is enough for
the first cut; the picker shows a swatch.

Who sees what:

- **Mine.** A player's default mat, and an override per commander (keyed by
  the commander's card name; a partner pair by both names, sorted). The mat
  a game shows for me = the override for the commander I'm playing, else my
  default. Set in the account page (`Account.tsx`), and a per-deck shortcut
  from the deck's commander in the Decks tab if it is cheap.
- **Theirs.** Opponents' tiles and focus boards show *their* mat, unless
  the viewer has turned that off ("Show opponents' mats", on by default,
  in `SettingsSheet` — a per-browser preference like the others in
  `settings.ts`) — then everyone gets the plain felt. A player can also keep
  their mat to themselves ("Others see my mat", on by default, on the
  account page, server-side) — then opponents get the plain felt for them.

Where it lives: the choice is the player's, per account, not per browser,
so it goes on the user record (`UserStore`, `/api/me`) as
`mats: {default: id, by_commander: {name: id}, share: bool}`, and the
game carries the resolved mat per seat so every viewer agrees: put it in
`seat.joined` (`xmage_game.py`; the event already names the seat's deck)
when the seat's user has shared it, so replays show the mats the table
had, and the client reads it off the event stream like everything else
(`docs/board-ui.md`: "everything user-visible hangs off the event
stream"). AI seats get a mat too — pick from the deck's colour identity —
so a pod doesn't look like one dressed player and three grey ones.

Keep it out of the engine and the protocol. Check contrast: the glow
states (`.actionable`, `.targetable`, `.active` border) and the pills must
read on every mat; verify at 390 and 1440. `docs/board-ui.md` gets a
"Playmats" section.
