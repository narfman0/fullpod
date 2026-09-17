# Client: small follow-ups (`docs/board-ui.md`)

- Auto-tapper order (from the Crystal Vein report, `docs/board-ui.md` "Tap
  your own mana first"): tapping a source yourself is the fix that landed;
  the automatic path still taps in battlefield order and asks a
  multi-ability source only when it reaches it. Worth revisiting only if
  the manual path isn't enough in play. The report trailed off at a
  Twilight Mire colour prompt after the overpaid cast — not reproduced.
- A human seat not restored after an engine stall (report `f4c67e2c56`,
  filed on the bridge engine: the bridge logged "Ping failed" and never
  reconnected while the spectator did). The bridge is gone; check that
  the seat engine's path reconnects a human seat after a stall before
  closing this.
- Keyboard follow-ups (`docs/board-ui.md` "Keyboard"): Arena's Enter /
  Shift+Enter (pass until the opponent acts / pass the turn) need a
  server-side "until end of turn" stop rule; a held-Ctrl temporary full
  control would need stops sent on keydown/keyup.
- Landscape phones: the ring is already on the left/right edges, but the
  default card scale there is 2 (the ≥ 761 px default), so my board's
  cards overflow behind its zone strip (`docs/board-ui.md` "Known gaps");
  a landscape-aware default scale is the fix.
- Ability picker as a tap-menu on the card.
- Per-controller printing lookup (opponent's copy of your card shows your
  art).
