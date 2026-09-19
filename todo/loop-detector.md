# Loop detector: notice a repeated action and say so — the banner, before any shortcut

Replaces `todo/going-infinite-detector.md` (investigated 2026-09-19). The
question was whether the paper shortcut rule (CR 727) is cheap or real
work. Detection is cheap — one key, one microsecond, no engine change —
and it is not the same detector the file assumed. What to do once it
fires is the expensive half, and it stays unbuilt until the banner has
told us the detector fires on real games and not on anything else.

## What the investigation found

**The engine already has a loop detector, and it is the wrong one for
us.** `GameImpl.checkInfiniteLoop` (called from `resolve()` every time a
stack object leaves the stack) remembers the last four distinct source
ids, counts resolutions where the stack never got shorter, and **resets
the moment any player's life goes down**. Past 15 it asks every player in
range "Draw game because of infinite looping?" — a `chooseUse`, and
`SeatPlayer extends HumanPlayer`, so that question reaches our seat today
as an ordinary `GAME_ASK` and renders as an unexplained yes/no in the
board UI. Two things follow. A *winning* loop — a drain, a damage loop,
anything that takes life — never trips it, by design; and what it offers
the loops it does trip is a **draw**, the opposite of what the person
looping wants. It is a safety net against a hung game, not a shortcut.
Detection needs nothing from the engine. (Engine candidates, noted only:
publish the counter as a hint on the decision result; give the draw
prompt a message the board can explain. Neither is on the critical path,
and engine changes are one at a time.)

**A same-state hash is cheap, and catches the wrong loops.** Cost was
never the question: hashing the board and stack out of the payload the
driver already holds is 6–10 µs per decision, against the 11.4 µs
`seat_loop.emit_board` already spends serialising the same board into
`board_sig` on every decision, and against the round trip every decision
that reaches a person makes through the browser (no per-decision engine
cost is on the record; for scale, the dev box takes 0.1–0.4 s to produce
a game's *first* decision, `docs/game-runtime.md`). The problem is
that an exact state hash **never repeats during a loop that is going
somewhere**: the life total, the token count or the graveyard moves each
pass, which is exactly what makes the loop a win. On a synthetic
30-iteration loop the exact hash fired zero times at K ≥ 4. Blurring the
state until it does repeat — a multiplicity-blind "shape" hash plus a
separate progress vector, fire when the shape recurs and the progress
moved — works (0 false positives, fires on iteration 4), but it is a
board model to write and maintain for what the next candidate gets for
1 µs.

**The repeated action is the detector, with one normalisation.** The key
must drop engine object ids. A loop that mints a new permanent each pass
(Kiki-Jiki and a Conscripts; any token loop) writes a fresh id into
`choices` and into the answer every iteration, so the raw
`(question, choices, answer)` key — the one `goldens.py`'s own recorder
already uses in `drive()`'s `recent` deque to stop a scripted seat
looping — **never fires** on it: 0 of 30 iterations. Keyed on card names
instead, it fires on the fourth.

## The detector

Key, per seat:

    (action_type, message, sorted names on the menu, name of the card picked)

Counted only for answers that are **not a pass**: a loop iteration always
contains at least one real action, and counting passes is what makes a
full-control turn (ten "Play instants and activated abilities" windows,
all passed, one seat, one turn) look like a loop.

Reset on a turn change, and whenever any other seat answers anything —
"an opponent responded" ends the loop's premise, which is also what
`PassUntil` means by a stack-shaped hold.

Fire at **K = 4** distinct repeats.

## Numbers

Measured over the nine goldens (`server/tests/goldens/*/decisions.jsonl`:
1,691 seat decisions, 97 turns, 2- and 4-seat games, no combo in any of
them) and a synthetic 30-iteration loop shaped like the protocol.

How they were taken, since the scripts were session scratch and are not
in the repo: each false-positive row is a replay of the recorded
`decisions.jsonl` through one candidate key function outside the server
— key each line's result and answer, skip the passes, apply the reset
rules above, count firings at each K. The synthetic loop is 30 passes of
a cast/copy cycle shaped like the protocol, minting a fresh object id and
moving one life total and one token count every pass. The per-decision
costs are `timeit` over a single recorded decision payload, with
`json.dumps` of the same board as the `board_sig` baseline. The one
measurement that has to keep holding is the goldens' zero, and it is
specified below as a test rather than left as a number.

Decisions a game costs:

| | asked of the seats | per turn | reaching a person | per turn |
|---|---|---|---|---|
| nine goldens, 97 turns | 1,691 | 17.4 | 357 | 3.7 |

The server's smart stops (`is_empty_priority_window`, `should_auto_pass`)
absorb 79 % of what the engine asks. What is left — a median of **3
questions per action taken** (mean 6.3, max 30) — is what a loop
multiplies: a 100-iteration combo is ~300 questions a person answers by
hand, each a round trip through the browser. The pathological case is
already on the record: the 21 MB game in `docs/replay-notation.md` was a
headless client stuck in a cast/pass loop — **3,966 decisions against 88
log lines**, which is the signature stated plainly.

False positives, same reset rules, over those 1,691 real decisions:

| K | exact state | raw question | normalised action | shape + progress |
|---|---|---|---|---|
| 3 | 26 | 25 | 0 | 0 |
| 4 | 0 | 0 | 0 | 0 |
| 6 | 0 | 0 | 0 | 0 |

Detection, on the synthetic loop:

| detector | fires |
|---|---|
| exact state hash | never (life and token count move every pass) |
| raw question + answer key | never (a new object id every pass) |
| normalised action key | iteration 4 (K=4), 12 questions in |
| shape + progress | iteration 4 |

Cost per decision: normalised action key **1.0 µs**; exact state hash
8.6 µs; shape + progress 9.5 µs; the `board_sig` `json.dumps` already in
`emit_board` 11.4 µs. Nothing here is a cost question.

## What to build

- **The key and the detector, pure, in `bridge_protocol.py`** next to
  `should_auto_pass` — `loop_key(result, answer)` and a small
  `LoopWatch` the driver owns per seat (the shape `PassUntil` already
  has). It sees what `seat_loop.human_loop` sends: the result and the
  chosen option, after the auto-passes, before `game.answer`.
- **A banner and nothing else.** On the fourth repeat, one
  `engine.message` to that seat: "Looks like you've gone infinite —
  <card> four times with nothing between." It fires once per key per
  turn; it never blocks, never changes an answer, never reaches the
  opponents. This is the whole point of the first cut: learn whether it
  fires on real games before building anything that acts.
- **A count on the stream** so the question can be answered from a
  replay: `loop.detected {key_label, repeats}` once per firing, seat-
  scoped. `review.py` keeps the *end* of an over-long transcript, so a
  300-decision loop pushes the rest of the game out of the review prompt
  — a `loop.detected` line is what a reviewer would have instead.
- **Tests** in `server/tests/test_bridge_protocol.py`: the detector over
  every golden's `decisions.jsonl` fires zero times (the regression that
  matters — a new golden that trips it is a false positive to fix); a
  hand-built loop fixture fires exactly once at the fourth repeat; a
  full-control turn of ten passes by one seat fires nothing; an
  opponent's answer between two repeats resets it.
- `docs/game-runtime.md` "Decisions in play" gains a short paragraph:
  what the detector is, what the engine's own `checkInfiniteLoop` draw
  prompt is and that it is a different thing, and that the banner is
  informational.

## Not this, yet

- **Repeat ×N** (the paper shortcut: replay the recorded action N times,
  the engine still running every iteration). It is the point of all
  this, and it is blocked on evidence the detector fires. Two things
  already check out for it: the recorded answer must be **re-resolved by
  name** against each iteration's fresh `choices` (the same
  normalisation the key needs — the id is different every pass), and
  `seat_loop.py` already emits a bare `decision.taken` with no matching
  `decision.requested` for a held pass, so "Repeat ×100" has a precedent
  as one log line over N real engine events. Undo covers it: one
  `rollback` with `turns=0` restarts the whole turn, loop included —
  inheriting the known limit that neither undo is in the record, so a
  resume after one may diverge.
- **A pilot concede.** It is two seams, not a prompt change.
  `options_for` never offers `__concede__` — it is a header button and an
  HTTP route (`POST /api/games/{id}/concede`), answered into the router
  as a marker — and `XMageGame.concede` looks the seat up in
  `human_seats`, so an AI seat cannot concede even if its model asked to.
  Whether Haiku would use a concede sensibly is unmeasurable until it can
  be offered one, and the model policy in force says opponent quality is
  not the current goal.
- **Offering the opponents a concede prompt.** Same reason, plus: the
  banner has to be shown to be right before anything is offered to
  anyone else.
