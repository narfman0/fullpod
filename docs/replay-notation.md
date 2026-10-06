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

## Why a stream reaches 53–92 MB (measured 2026-10-05, #71)

The largest streams on `fullpod-dev` (240 games, 600 MB of `events.jsonl`
in all) are four-player games against three CPUs, and in each of them
boards are the file:

| game | stream | `board.state` | avg / max board | gzip -6 | zstd -3 |
|---|---|---|---|---|---|
| `5760aacd02d6` — 497 Scute Swarm tokens on one battlefield | 92 MB | 815 events, 98 % of bytes | 111 / 261 KB | 5.0 MB (18×) | 0.27 MB (337×) |
| `5a452886bf45` — #41's Seeker of Skybreak loop | 53 MB | 4,768 events, 94 % | 11 / 11 KB | 0.72 MB (74×) | 0.34 MB (158×) |
| `c1974c78d44f` — 41 Moloid tokens | 15 MB | 512 events, 90 % | 27 / 44 KB | 1.27 MB (12×) | 0.16 MB (95×) |

Everything else is small: `engine.perf` 0.6–4.8 % (2.5 MB in the
Seeker game, one per engine result), `decision.requested` up to 7 %,
log lines about 1 %.

The cause is `seat_loop.emit_board`: every result that asks the human
seat something — the windows `human_loop` auto-passes included
(board-ui.md "Continuous boards") — appends the engine's whole board as
one `board.state`: every player, every card, and each card's full
`rules` text. The board is a full copy each time, never a reference or
a delta, so what grows a stream is the number of stops times the size
of the table:

- **Rules text is 40–44 % of board bytes**, repeated per card per board:
  `5760aacd02d6` carries 40 MB of it made of 118 distinct strings
  (18 KB). A token copies its source's text, so 497 Scute Swarms are 497
  copies of the same lines in every board. Since #78 most of it stays
  out ("Printed text stays out of the stream" below).
- **Almost all of each board is the board before it.** Keyed by seat,
  zone and card id, the cards and fields that changed since the seat's
  previous board are 2.5–8 % of board bytes; in every one of these games
  most players are unchanged from one board to the next (57–75 %).
- **The content gate looks one board back.** `emit_board` skips a board
  identical to the last one it sent, so a loop that flips a card back
  and forth passes it every time: the Seeker game has 4,768 boards and
  76 distinct ones, 4,696 of the changes being one Seeker tapping and
  untapping (2,350 activations, each also a log line and a perf record).
  That loop is the engine bug #41 fixed, so this stream is a record of
  it rather than the shape of a played game; the token games are.

What it costs, by reader:

- **Compressed storage, none to speak of — with zstd.** gzip's window
  is 32 KB, so once a board outgrows it the repeat it should find (the
  previous board) is out of reach: the 92 MB stream only gets 18×. zstd
  at level 3 (a window of megabytes, at gzip's speed) gets 95–337× and every one of
  these streams lands under 0.4 MB; xz and zstd -19 gain little more.
  The bucket (production.md step 5) compresses with zstd for this
  reason.
- **A running game holds its stream in memory** (`EventStream._events`):
  parsed, the 92 MB stream is 309 MB of Python heap, the 53 MB one 232 MB.
- **Every read parses the whole file**: `load_events` `json.loads` every
  line, so one `/board?at=` keyframe while scrubbing `5760aacd02d6` is
  about a second and a 0.4 GB peak. The keyframe split below fixed
  first paint, not this.

Storing each board as a per-card delta against the seat's previous one,
with a full keyframe every 50 boards, re-encodes the three streams to 9.0
/ 6.1 / 3.1 MB (zstd: 0.24 / 0.31 / 0.15 MB) — the memory and the reads
drop about tenfold and the bucket does not change. That is #76.

### Printed text stays out of the stream (#78, 2026-10-06)

Nobody decided the stream should carry every card's text, and for a card
that is its printed self it is only XMage's rendering of what the client
already looks up by name (`/api/cards/by-name/`). `emit_board` now drops
`rules` from a copy of the board before the append (`board_text.py`; the
engine's result, which the pilots read, keeps them); `hints` always stay.

The bridge's `modified` flag compares a permanent's rules with its printed
card: the view's `original` for a token or a permanent the viewer
controls, and since #79 (`pin/2026-10-06`) the card read from the game for
anyone else's face-up permanent — XMage builds `original` only for what
the viewer controls, so before that an opponent's permanent was never
flagged (Urborg made their Forest tap for {B}, and only `rules` said so).
The rule is therefore:

- **Battlefield:** drop when the name resolves to a one-faced card and the
  permanent is vouched for — not `modified`, not a token, copy or face
  down, whoever controls it — or its rules equal a vouched permanent's of
  the same name on the same board (a Scute Swarm token beside the Scute
  Swarm). Everything else keeps them.
- **Hand, graveyard, exile, commanders, a public library top, revealed
  and looked-at piles:** drop when the name resolves to a one-faced card.
  The known limit: an ability granted to a card outside the battlefield
  (Snapcaster Mage's flashback) reads as printed text on the sheet.
- **Resolves** is `CardIndex.one_faced`: `get(name)` succeeds, the case-
  and diacritic-folding the client's lookup has, and the card has one
  face. A face name (`Murkwater Pathway`, `Stomp`) or a multi-face card's
  full name (`Fire // Ice`, whose row carries the first face's text) keeps
  its text. A generated token keeps its own (the index has no tokens, and
  `Treasure`, `Spirit` or `Blood` resolve to unrelated cards); a copy
  token drops it only by equalling a vouched card. Command-zone objects
  (emblems, dungeons, planes) are never touched. Cached per name, so a
  board costs about 0.5 ms.

Re-encoded through it with the real card index (compact JSON, as the
stream writes it):

| game | boards before → after | stream before → after | the issue's rule (`modified` or unresolved) |
|---|---|---|---|
| `5760aacd02d6` | 90.2 → 51.7 MB (−43 %) | 91.9 → 53.3 MB | −46 % |
| `5a452886bf45` | 49.6 → 36.7 MB (−26 %) | 53.2 → 40.3 MB | −44 % |
| `c1974c78d44f` | 13.8 → 8.7 MB (−37 %) | 15.3 → 10.3 MB | −46 % |

The gap to the literal rule was opponents' permanents: a third of the
Seeker game's rules bytes were on CPU battlefields nobody vouched for.
#79 closes it — the bridge compares every face-up permanent with its card
(the one it already read from the game for `base_power`), and
`board_text` vouches for any unflagged face-up permanent:

| game | boards before → after | stream before → after | opponents' plain permanents flagged |
|---|---|---|---|
| `5760aacd02d6` | 90.2 → 50.2 MB (−44 %) | 91.9 → 51.8 MB | 10 191 of 19 170 |
| `5a452886bf45` | 49.6 → 31.0 MB (−37 %) | 53.2 → 34.6 MB | 9 461 of 75 810 |
| `c1974c78d44f` | 13.8 → 7.8 MB (−43 %) | 15.3 → 9.4 MB | 967 of 8 541 |

These are estimates: the streams were written by the engine before #79,
which never flagged an opponent's permanent, so the flag was supplied
after the fact. Each opponent's permanent that was face up, not a token
and not a copy was marked `modified` when its rules differed from the
seat's own rendering of that card's printed text — `new CardView(card,
null)` through `Fmt.splitRules`, what `Views.printedCard` compares with,
run for the 62 names those battlefields hold — then the boards went
through `strip_printed`. That rendering is of a fresh card, not the
game's; the one line the game adds in these streams, a commander's
"Commander 1 time played from the command zone", is missing from the
game's card too (the viewer's own commanders on the battlefield read
`modified` in the same streams), so the estimate flags opponents'
commanders exactly as the engine flags the viewer's. What gets flagged in
these games: the Gitrog player's Urborg on every opponent's land in
`5760aacd02d6`, the opponents' commanders after their first cast, a
Thriving land's chosen colour. The literal rule's −46 / −44 / −46 % stays
out of reach on purpose: it dropped those flagged permanents' text and
tokens' own text, which is exactly what the index can't supply. #76's
delta numbers above were measured before both cuts.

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

Not proposed: a client-side reducer (the engine is the reducer), a
notation that tries to be board-complete. Delta encoding of boards was
on this list while the keyframe split looked like enough; a four-player
token game showed it is not for memory and reads ("Why a stream reaches
53–92 MB" above), and it is #76.

## Numbers to hold it to

- A 20-turn game's replay first paint: today the whole file (1–5 MB);
  after step 1, ~100 KB + one 5–10 KB keyframe.
- The engine record: 1.7 MB → ~100 KB after step 2.
- FPN for a 24-turn 1v1: ~150 lines, ~8 KB.
