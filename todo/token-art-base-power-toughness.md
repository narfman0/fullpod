# Token art keys on printed P/T, but the board sends current P/T — a pumped Beast asks for the wrong signature

`token_art.signature` splits same-named tokens on power/toughness (a 3/3
and a 4/4 "Beast" are different prints). The seat's `permanentInfo`
(`Mage.Player.Seat` `Views.java`) puts `perm.getPower()` on the board card —
the current value — so a 3/3 Beast under an anthem looks up `beast|4/4` and
shows the 4/4 print's art, and one with a +1/+1 counter and no matching
print goes back to the text tile. Every other consumer of `power`/`toughness`
(the tile, combat math, the LLM prompt) wants the current value, so the
board field stays as it is.

Fix, in the engine fork (one engine change at a time, own `engine/mage`
clone, pin + tag + push per `AGENTS.md`): `PermanentView.getOriginal()` is a
`CardView` of the token as created (`new CardView(token.copy(), null)`),
whose power/toughness are the printed ones. Emit them as `base_power` /
`base_toughness` on token permanents only, and have
`useCardReader.tokenKey` / `getTokenArt` send those when present, falling
back to `power`/`toughness` (older seat, or a non-creature token). Shapes:
`BoardCard` in `shapes.py` and `web/src/types`. Tests: the seat harness for
the new fields, `test_token_art` for the client-side key needs nothing new.
