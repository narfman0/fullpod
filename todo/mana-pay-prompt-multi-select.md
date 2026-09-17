# The mana prompt as one multi-select: sources lit, a running total, "Pay"

Companion to the engine rule (`docs/engine.md` "SeatPlayer", pin 2026-09-17m): once the engine
asks whenever the choice matters, the ask has to be cheap. Today the
`mana` decision kind (`GameView.tsx`; server `decision_kind` for
`GAME_PLAY_MANA` / `GAME_PLAY_XMANA`) is the engine's own loop — "Tap a
mana source", one source per prompt, repeated until paid, Cancel to back
out — so a {3}{G}{G} spell that asks is five round trips on a phone.

Make it one decision the way attackers are: the cost being paid in the
action bar with the pool already subtracted, every offered source lit
(`tap_source` choices map onto cards by id, a source with several
abilities opens the same picker it does today), a running "paid / owed"
as sources are selected, and a Pay button that lights when covered. The
client then answers the engine's sequential prompts from the selection in
order; a pick the engine rejects (restricted mana, a colour that no longer
fits) drops back to the single-source prompt with the rest still selected.
Pool mana (`pool_mana` choices) is spent first, automatically, as the pool
is today.

Keep: Cancel at any point, ↶ Undo after the fact, and the pre-tap path —
a player who taps sources at priority first never sees the prompt.
Record it under `docs/board-ui.md` "Tap your own mana first".
