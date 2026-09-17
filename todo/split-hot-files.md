# Split the files every change touches

Refactors that reduce the conflict surface between parallel tasks
(`docs/multi-agent.md`): `xmage_game.py` (764 lines, every engine change
touches it — check what remains of it after the seat engine),
`GameView.tsx` (~900 lines, every UI change), `app.css` (one file for
every style), `types.ts`; split by feature so two tasks rarely touch the
same file. `bridge_protocol.py` and `pilot.py` are already narrow. Weigh
against the cost: a solo dev most days; do the split where two agents
have actually collided, not speculatively.
