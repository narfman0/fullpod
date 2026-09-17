# Replays: what the record is, and a notation for games (investigated 2026-09-16)

Prompted by two things: replay downloads are the whole `events.jsonl`, and
the user's idea that a game should have a notation the way chess has one —
"paste a game like a PGN". This note measures what a game leaves behind
today, shows that the compact record already exists, and proposes the
shape: **seed + decisions as the record, boards as keyframes, notation as
a rendering** — not a fourth copy of the game.

**Notation retired (owner decision, 2026-09-17).** The record — seed,
decklists, ~100 KB of decisions — is already the serializable game and
does every machine-facing job (resume, replay, goldens, "paste a game"
as a record upload). What FPN added on top was human-facing (text to
paste, a readable report header, a pilot-readable game) and every one of
those is deferred by a decision in force (no public host, triage reads
the replay, opponent quality is not the goal). There is no notation task
and none should be opened; steps 3–4 below stay as the record of the
sketch. Step 2 (a `state_hash` instead of a full state per decision in
the engine record) is independent of notation and remains a worthwhile
engine change when someone is in the fork for record size.

## What a game leaves behind (measured)

Three files per game, for a played 24-turn 1v1 (`28b3eaca51ad`) and a
19-turn 1v1 with big boards (`e3479f0ada53`):

| file | what | size | of which |
|---|---|---|---|
| `events.jsonl` | the app's stream: boards, decisions, log lines | 1.07 MB / 5.18 MB | boards 0.90 / 5.05 MB (85–97 %) |
| `game_events.jsonl` | the observer's engine stream: prose actions + state snapshots | 1.23 MB | snapshots 1.18 MB, 223 actions 0.05 MB |
| `server_game_events.jsonl` | the engine's record the resume feeder replays | 1.75 MB | 439 decisions, each with a full `state`; **94 KB without them** |

A board is 5–10 KB (names, ids, rules text of modified cards, counters)
and there is one per decision stop (179 and 523). The 21 MB game cited
earlier in the TODO was a headless client stuck in a cast/pass loop
(3,966 decisions, 88 log lines) — a pathological record, not a played one;
real games are 0.4–5 MB.

So the record of a game — enough to re-derive every board by replaying
through the engine, which `POST /api/games/{id}/resume` already does — is
**the seed, the decklists, and ~100 KB of decisions**. Everything else is
a rendering: boards are the engine's view at each stop, log lines are the
engine's prose.

## Are boards derivable without the engine?

No, not in general, and the notation should not pretend otherwise. A
client-side reducer would have to implement state-based actions,
replacement effects, triggers, layers — the rules engine. Chess notation
works because the board is a pure function of the moves; here the board
is a function of the moves *and the rules*, and the rules live in XMage
(~30 k card implementations). The engine is the reducer, and it is
deterministic given the seed (`save-resume.md`: the feeder replays a
record with a per-decision divergence check).

Two consequences:
- Boards are **keyframes**, kept at decision stops (what we have), not
  something to recompute on a phone.
- A notation is bidirectional only if it maps 1:1 onto the decision
  record's `response` fields (a target's short id, a mode index, an
  amount). Then "paste a game" = feed the decisions to the engine from
  the seed — the resume path — and the engine renders every board.

## The notation (FPN, a sketch)

One line per turn segment, players by seat, the engine's short ids in
brackets where a card is not unique. Derived from `decision` +
`game_action` records; this is a rendering, the decision record is the
source.

```
T1 You: L Forest · C Sol Ring · X
T1 AI-1: L Island · X
T4 You: L Forest · C Kogla, the Titan Ape {4}{G}{G} (Selvala GG, Forest, Cmd Tower, Talisman) · X
T4 AI-1: A Hada Spy Patrol[276] → You · X
T4 You: B Scavenged Brawler[73d] > Hada Spy Patrol[276] · X
T5 You: C Return of the Wildspeaker {4}{G} M1 · !mana  (cancelled: 4 of 5)
T9 You: R Terramorphic Expanse ~cancel
```

Tokens: `L` land, `C` cast (+ cost, + `(sources)` when the player chose
them, `M<n>` mode, `> target` targets), `R` activate, `A` attack (`a,b →
seat`), `B` block (`blocker > attacker`), `X` pass, `K` keep / `MULL`
mulligan, `D<n>` amount, `P<n>` pile, `U` undo, `!` an engine outcome
worth a mark (a cancelled cast, a countered spell). Hidden information
never appears except as it becomes public by the action (a discard names
the card). Ambiguity is resolved the way the record does it: short ids.

What it buys: a game as text (a message, a bug report, a forum post), a
log that *is* the record rather than a rendering of it, and a pilot
prompt that could read a game the same way a person does. What it does
not buy on its own: smaller replays — those come from the keyframe split
below, which the notation sits on top of.

## The practical shape

1. **Split the stream for replays** — landed 2026-09-16:
   `GET /api/games/{id}/events?boards=0` and `GET /api/games/{id}/board?at=`;
   the replay fetches the current stop's keyframe and prefetches the next
   (`Replay.tsx`). Measured on `28b3eaca51ad`: 1.07 MB → 182 KB first
   paint, ~1.8 KB per keyframe while scrubbing. Live play unchanged.
   The original plan, for the record:
   `GET /api/games/{id}/events?boards=0` returns the stream without board
   payloads (~100 KB for a long game) and `GET /api/games/{id}/board?at=
   <seq>` returns one keyframe; the replay viewer fetches boards as you
   scrub (a stop ahead, cached). Live play is unchanged (boards still
   stream to the seat). One field on the event (`board_ref`) instead of
   the board itself is enough.
2. **Write the decision record without embedded states** — the engine
   record keeps a full `state` on 415 of 439 decisions for the divergence
   check; a `state_hash` (already present on some) is enough for the
   check and the file drops 15×. Fork change; the goldens carry the
   record so they would regenerate.
3. **Render FPN** from the record (server, `notation.py`): a pure function
   `(game.created, decisions, actions) → text`, shown on the History row
   ("Copy game") and at the top of a report. Rendering only; nothing is
   stored twice.
4. **Import** (later): FPN → decision list → the resume feeder from the
   seed. This is the "paste a PGN and watch it" feature; it exists the
   day the notation is 1:1 with the record's response fields, which is a
   constraint on step 3, not new work.

Not proposed: delta encoding of boards (the keyframe split removes the
need), a client-side reducer (the engine is the reducer), a notation
that tries to be board-complete.

## Numbers to hold it to

- A 20-turn game's replay first paint: today the whole file (1–5 MB);
  after step 1, ~100 KB + one 5–10 KB keyframe.
- The engine record: 1.7 MB → ~100 KB after step 2.
- FPN for a 24-turn 1v1: ~150 lines, ~8 KB.
