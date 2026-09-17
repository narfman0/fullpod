# Client: small follow-ups (`docs/board-ui.md`)

- A human seat not restored after an engine stall (report `f4c67e2c56`,
  filed on the bridge engine: the bridge logged "Ping failed" and never
  reconnected while the spectator did). The bridge is gone; check that
  the seat engine's path reconnects a human seat after a stall before
  closing this.
- Keyboard follow-ups (`docs/board-ui.md` "Keyboard"): Arena's Enter /
  Shift+Enter (pass until the opponent acts / pass the turn) need a
  server-side "until end of turn" stop rule; a held-Ctrl temporary full
  control would need stops sent on keydown/keyup.
- Peek at an opponent's board while a key is held (report `94e936c39e`):
  Shift+[1–9] shows that player's board and hides it on release — a
  held-modifier temporary reveal, like the held-Ctrl full control above.
- Ability picker as a tap-menu on the card.
- Per-controller printing lookup (opponent's copy of your card shows your
  art).
