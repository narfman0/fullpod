# Mulligans: confirm London is what we play, and expose the table's rule at game creation / the pod lobby

What the engine does today (`GameHost`): both formats are built with
`MulliganType.GAME_DEFAULT.getMulligan(0)`, which in XMage is
`LondonMulligan` with **zero free mulligans** — the goldens show "Mulligan
down to 6 cards?" (`server/tests/goldens/charms-duel/record.jsonl`). So the
London rule is in force: draw seven, bottom one per mulligan taken. Two
things to close:

1. **Verify the shape end to end, not just the prompt.** After a "yes", the
   engine asks which cards go to the bottom (a `GAME_SELECT`/`TARGET`
   question) — check that renders and answers through the seat for a human
   and a pilot (`pilot.py` answers the yes/no by land count; does it get a
   sane bottom choice, or the safe default?), and that the free-practice
   path (XMage's own AI) does the same. `docs/api.md` still shows a
   mage-bench-era "Mulligan for free, draw another 7 cards?" prompt —
   update or drop the example.

2. **Expose the rule.** Commander tables commonly play one free mulligan in
   multiplayer (the London rule as written has none). Add a game/table
   option, default matching what the engine does now: `free_mulligans`
   0 or 1 (XMage's `Mulligan(int freeMulligans)` is the whole
   implementation — `LondonMulligan.mulliganDownTo`), shown at `NewGame`
   and on the pod table next to the other table options, and in the game
   header so a joining player sees the rule. Plumbing is `GameCreate` →
   seat host `Config` → `GameHost`; an engine-side change (own clone,
   pin bump, `AGENTS.md`). Vancouver/Paris are not wanted — London only.

`todo/starting-player-roll-off.md` adds a table option through the same
plumbing; whoever does the second one should reuse the first's shape.
