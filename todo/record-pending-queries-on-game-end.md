# Engine record: write the pending query when a game ends

Left open from the "Unknown (3cc3a2fd) (activate)" fix (2026-09-17,
engine `pin/2026-09-17c`; reported by the user testing Meren, game
`b1f8cf612e6c`, T7 — the engine keyed a transforming double-faced card's
front-face half (`TransformingDoubleFacedCardHalf`, Growing Rites of
Itlimoc in hand) as a playable object beside the main card, so the seat
got an unnamed "activate" next to the real cast; faces are now skipped,
any object the views can't place is named from the game with its zone
and logged at WARN, and the harness has a Growing Rites deck listing each
copy in hand once): a decision that is open when a game ends is never
written to the record, because the collector buffers until the answer.
The report's engine record therefore had no trace of the choice. Write
pending queries on `game_end` so a report filed at an open decision
carries it.
