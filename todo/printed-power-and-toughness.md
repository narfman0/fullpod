# A creature whose power or toughness differs from its printed pair shows it: the current number coloured on the board, the printed pair in the card sheet

Owner decision 2026-09-26: the printed pair only, not the list of what
changed it. Two of the three reports on `fullpod-dev` that week were a
player reading a rules-correct number as a bug, and both would have been
"oh, something is acting on it" with the printed pair in view:

- `237c17a7e3` — "I have a Rhythm of the Wild on the battlefield and cast
  a 2/1 Seeker of Skybreak. Rhythm triggers and I give the seeker a +1/+1
  counter. My seeker is now a 1/2." (Isperia's Gravitational Shift,
  -2/-0 to creatures without flying, on another player's board.)
- `d8e85f3b6f` — "Where Ancients Tread did not trigger when my 8/8 Oreskos
  Explorer created two token copies of itself" (Octavia's magecraft set
  the original's base to 8/8 until end of turn; the tokens copy the
  printed 2/1, as the rules say).

The board showed 1/2 and 2/2 with nothing to say they weren't printed:
`modified` compares the rules text alone (`docs/board-ui.md` "Board
legibility"), so a P/T-only change carries no signal at all.

## What to build

**Engine (`Mage.Player.Seat`, `Views.permanentInfo`).** The printed pair
is already read for tokens (`base_power` / `base_toughness` from
`PermanentView.getOriginal()`, `pin/2026-09-19b`, where token art is keyed
by it). Send it for every creature. Two cases to check before trusting
`getOriginal()` for a non-token, with a test each in the seat harness:

- a **copy** (Clone as a Seeker): `original` is built from the card, so it
  may say Clone's 0/0 while `power` says 2/1 and every copy would colour.
  If so, the copy's printed pair is the copied card's; if that isn't
  reachable from the view, omit the pair on `isCopy` rather than
  mis-colour — no signal beats a wrong one;
- a **face-down** permanent (morph, manifest): must not carry the real
  card's printed pair, which is hidden information. `face_down` is already
  on the view; omit the pair with it.

The token-art keying must keep working unchanged (same fields, same
values for tokens). Pin bump, tag, `engine/mage.pin`, goldens re-recorded
(`docs/engine-fork.md`); `docs/engine-ui-surface.md` row for `original`
updated.

**Board (`Board.tsx`).** When `base_power`/`base_toughness` are present and
differ from `power`/`toughness`, the `.pt` span gets a class: higher than
printed one colour, lower another, plus a cue that is not colour (an
underline or a dot — the pair is unreadable to a red/green colour-blind
player by colour alone). Title: "Printed 2/1". Mixed (power up, toughness
down) reads as changed, not as one of the two. The board-motion signature
(`Board.tsx` ~line 202, current `power`/`toughness` already in it) does
not take the printed pair: a card doesn't move because an anthem left.

**Card sheet (`CardSheet.tsx`).** Under the current P/T, "Printed 2/1"
when it differs, next to the existing "Damage marked this turn" line. The
sheet is where the explanation lives when there is one; today that is the
current rules, counters and attachments it already lists.

**Not in this task.** Naming what changed it (the layer-7 effects and
their sources) is a second step, only if the printed pair turns out not
to be enough — it is a real bridge change (walk the game's layered
effects that apply to the permanent, describe each) and would also feed
the pilot prompt. Planeswalker loyalty (`1cb651fa62`, damage the player
hadn't noticed) is a sibling, not this.

## Done when

- `make check`, seat harness green with the copy and face-down cases;
- a Seeker under Gravitational Shift on `fullpod-dev` reads 1/2 in colour
  with "Printed 2/1" in the sheet, a plain 2/1 reads as before;
- `docs/board-ui.md` gets a short record (the two reports as the why),
  and this file is deleted in the same commit.
