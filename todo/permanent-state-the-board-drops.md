# Permanent state the board drops: marked damage, phasing, whose aura it is, curses on players, the chosen X

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).
`PermanentView`/`CardView` carry these and `Views.permanentInfo` doesn't:

- **`damage`** — damage marked on a creature this turn. In combat it is
  the difference between "my 4/4 survives the next block" and not; XMage
  paints it on the card. Nothing on our board says a creature has 3 on
  it. First in this list.
- **`phasedIn`** — a phased-out permanent (Teferi's Protection, Guardian
  of Faith, phasing lands) is rendered like any other. It should look
  absent (ghosted, no controls) and say why.
- **`attachedControllerDiffers`** — `PlayerView.showInBattlefield` puts an
  aura on the battlefield of its *host's* controller, so an opponent's
  Pacifism sits in your host-group with nothing marking it as theirs
  (`nameOwner` is only set when owner ≠ controller, and both are the
  opponent). The `⇄ stolen` badge logic (`board-ui.md` "Board
  legibility") is the right shape: `controller` on the attachment when
  it differs from the host's.
- **`PlayerView.attachments`** — a curse attached to a *player* sits on
  its controller's battlefield with no `attached_to` (that field is only
  set for `isAttachedToPermanent`). Emit `attached_to_player: name` and
  let the seat tile show the curse count / names the way it shows
  commander damage.
- **`cardIcons` X** — the chosen X on a stack object or a permanent
  (`CardIconImpl.variableCost`, computed from `GetXValue`). The stack
  item and the permanent get `x: n`; the stack view shows "X=5".
- **`flipped`, `disguised`, `cloaked`, `transformed`, `mutated`,
  `pairedCard`, `bandedCards`, ring-bearer** — low: `face_down` already
  covers morph/manifest; disguise/cloak add ward and belong in the same
  flag with a `face_down_kind`; the rest when a precon has them.

## What to build

`Views.permanentInfo`: `damage` (only when > 0), `phased_out: true`,
`controller` on an attachment whose controller differs from its host's,
`attached_to_player`, `x` (from the icon, or `GetXValue` directly —
prefer the direct read so nothing depends on Swing icon plumbing);
`stackItems` gets `x` too. `BoardCard` / `StackItem` types.

Client: damage as a red pip on the creature's toughness ("4/4 · 3 dmg"
in the sheet, a small `−3` badge on the card); phased-out as a ghosted
card with no controls and "phased out" in the sheet; the attachment's
controller as the existing ⇄ badge with the title "Pacifism — <name>'s";
curses on the seat tile; X on the stack item's line. Motion for damage
landing is a `board-ui.md` known gap already — keep it separate.

One `Views` commit on the fork, a pin, the `BoardCard` fields, and the
badges; `docs/board-ui.md` "Board legibility" records what the board now
says.
