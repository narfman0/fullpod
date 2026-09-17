# A game notation (FPN) rendered from the record; "Copy game"

Investigated 2026-09-16 (`docs/replay-notation.md`): the record is
already the seed + ~100 KB of decisions (the resume feeder replays it);
boards are keyframes and are not derivable client-side (the engine is
the reducer). Real games are 0.4–5 MB, 85–97 % boards at 5–10 KB per
decision stop (the 21 MB game was a headless client stuck in a loop).

Order: (1) ~~split the replay stream~~ — landed 2026-09-16 (1.07 MB →
182 KB first paint, keyframes as you scrub); (2) fork: the engine record
keeps a `state_hash` instead of a full state per decision (1.7 MB →
~100 KB); (3) render FPN, the notation in the note, from the record —
"Copy game" on History and at the top of a report; (4) later, import FPN
→ decisions → the feeder from the seed ("paste a game and watch it"),
which only needs (3) to stay 1:1 with the record's response fields.
