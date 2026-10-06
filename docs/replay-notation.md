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
with a full keyframe every 50 boards, re-encoded the three streams to 9.0
/ 6.1 / 3.1 MB (zstd: 0.24 / 0.31 / 0.15 MB). What was built is that
without the keyframes ("Boards are changesets" below, #76).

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
keyframe estimate above was measured before both cuts.

### Face-down cards in any zone (#83, 2026-10-06)

`emit_board` also flags a face-down card wherever it sits
(`face_down.annotate`, after `strip_printed`): a card the engine named
`"<Kind>: <name>"` for its controller — `Foretell`, `Morph`, `Manifest`,
`Cloak`, `Disguise`, `Face Down` — whose name resolves in the card index
carries `face_down: true`, `face_down_kind` (the kind in lower case:
`foretell`, `morph`, `manifest`, `cloak`, `disguise`, `face down`) and
`printed_name`; a bare `"<Kind>"` carries the first two. `name` stays as
the engine sent it. Before #83 only a battlefield permanent had
`face_down`/`face_down_kind` (the bridge's), and `printed_name` is new on
every zone. A stream written earlier has none of it on an exiled or
foretold card, and a reader keeps working on the name. `printed_name`
reaches only the seat whose board it is: everyone else's read of a
running game carries the bare kind (`docs/board-ui.md` "Face-down
cards").

### Boards are changesets (#76, 2026-10-06)

A `board.state` stores its board as **`board_delta`**: what changed
since the same seat's previous board (`board_delta.py`). A seat's first
board is the delta from an empty board — the state said once, not a
copy. Everything else on the event (`moves`, `game_seq`, `revealed`,
`looked_at`) is as it was; `moves` still drives motion.

```
{"seats":   [key, …],               player order, when it changed
 "add":     {key: player},          a player new on this board, whole
 "players": {key: {"set": {field: value}, "unset": [field],
                   "zones": {zone: {"add": [card], "at": [index],
                                    "change": {id: {"set": {…}, "unset": […]}},
                                    "remove": [id], "order": [id]}}}},
 "digest":  "<16 hex>"}             sha256 of the board it makes
```

- **Keys.** A player is keyed by its `seat` id, else its `name` (older
  records), else its index; a board two players would share a key on is
  written whole. A **zone** is any player field that is a list of cards
  with distinct string ids on both boards — hand, battlefield, graveyard,
  exile, commanders (a commander shows in its zone and in `commanders`
  under one id, so the key is seat, zone and id). A zone appearing or
  going away (the engine leaves an empty one out), `top_card`,
  `land_drops` and a card list without ids are fields, set whole; so is a
  card's changed field. A card is added in full — the only time its
  remaining `rules` (#78) are written.
- **Order.** The cards that stay keep their order unless `order` gives the
  zone's ids; in the three streams below that never happened. An added
  card goes at the end unless `at` says where: the engine keeps a
  battlefield grouped, so a new Scute Swarm lands beside the others —
  writing each such zone's whole order was 61 % of the token game's
  delta bytes before `at`.
- **No keyframes** (owner decision, 2026-10-06). A keyframe would only
  guard against a wrong delta, and a wrong delta is checked for instead:
  if the deltas are right, copies are never needed.
- **Verified on write.** The stream holds each seat's current board
  (`EventStream._boards`; it needs it to diff). Before appending, it
  applies the delta it just made to that board and compares the result
  with the real one, byte for byte in canonical JSON (sorted keys, no
  spaces, UTF-8 — what the digest is over). Equal: the delta is
  appended. Not equal — a bug, never expected — the event carries the full
  `board` instead, a one-event reset the next delta builds on, the log
  says `board.delta_mismatch` (game, seq, seat, the differing paths, at
  WARNING, so the health page lists it) and
  `fullpod_board_delta_mismatches_total` counts it. Resetting rather than
  failing the game is the proposed default and the owner's call.
- **Where it is made.** In `EventStream.append`, after the stream's rewrite
  (engine usernames to labels), so the delta is of the board the stream
  stores. `seat_loop.emit_board` strips printed text (#78) and seats the
  players first; its old one-board-back content gate (`board_sig`) is
  the stream's empty delta now: an unchanged board with the same piles
  and no `moves` is not appended (`append_board`). Any other producer of
  a full `board.state` gets the same encoding.
- **Older streams read unchanged.** A full `board` means "replace" to
  every reader, so a record from before #76 needs no migration, and a
  parked one resumed after it continues with deltas. The finished ones
  are re-encoded anyway, for the bytes (below).

**Readers.** Each folds: applies the deltas in order, per seat
(`board_delta.Fold`; `boardFold.ts` on the client, which shares what is
unchanged between boards).

- **Live play.** The socket sends deltas. A socket opened with `?since=`
  past a seat's boards gets, before the events, one **`board.sync`** per
  seat — `{seq, seat, board}`, that seat's last board before `since`,
  folded in memory, redacted like the events, never written to the
  stream — which the client takes as a full board when it has nothing
  else. `useGameRecord` folds the stream it holds, incrementally.
- **Replay and share links** download the stream once and fold it:
  scrubbing is local and fetches nothing (`Replay.tsx`; `getBoardAt` is
  gone). `/events` serves a record from before #76 as deltas too —
  `as_deltas` re-encodes each full board after the seat's first against
  the one before it, checked like a write — so the one download is small
  for every game. When a live game it follows finishes, the replay reads
  the stream again from the start, since a finished record reads whole
  and a spectator's base was redacted.
- **`/board?at=`** (API and share consumers) and **resume** fold the
  stream: `/board` through `BoardIndex`, every board of a game by seq,
  in an in-memory cache of six games (derived, evictable, never
  persisted), checked against the delta's digest; a resume through
  `EventStream.load`, which leaves each seat's last board as the base for
  the engine's first board after it.
- **`review.py`** folds as it builds the transcript; a **problem report's**
  window carries each seat's first board in it whole and the rest as
  deltas, so it reads without the stream before it (`whole_first`).

**Redaction** (the security-sensitive part, `games.redact`). For a viewer
who is not the seat a board is for, on a running game, a whole board
loses every `hand` and `is_you` (`redact_board`, as before) and a delta
loses everything about them (`redact_delta`): no hand card added,
changed or removed, no hand order, no hand field set or unset, a new
player added with `hand: []` and `is_you: false`. Folded from the
redacted base, that is exactly the redacted board at every seq — the
tests fold randomised hand churn and the three real streams and compare
— and a spectator's `board.sync` is the same rule applied to the fold.
A redacted delta carries **no digest**: it is the whole board's, and
next to the public part of the board it would be a test a small hand
could be guessed against. `looked_at` (that seat's own scry, Sensei's
Top) is dropped too; it rode to spectators before.

Measured on the three streams (pulled from `fullpod-dev`, never
committed): stripped through #78's rule, written through the stream's
writer, then folded back and compared at every seq — zero mismatches,
zero resets, every digest right. Through #79's rule instead the #76
column is the same to 0.01 MB (2.53 / 4.37 / 1.89): a card's text is
written once, when it is added, whichever rule strips it.

| game | stream before #78 → #78 → #76 | boards | a running game's stream, parsed | `/board?at=` the last seq |
|---|---|---|---|---|
| `5760aacd02d6` | 91.9 → 53.3 → **2.53 MB** | 90.2 → 51.7 → 0.85 MB | 308 → 243 → 18 MB | 0.06 s cold (the whole fold), 1.2 ms cached |
| `5a452886bf45` | 53.2 → 40.3 → **4.37 MB** | 49.6 → 36.7 → 0.71 MB | 229 → 193 → 29 MB | 0.08 s cold, 0.1 ms cached |
| `c1974c78d44f` | 15.3 → 10.3 → **1.90 MB** | 13.8 → 8.7 → 0.30 MB | 61 → 49 → 10 MB | 0.03 s cold, 0.25 ms cached |

Parsed sizes are `tracemalloc` over `EventStream.load`; the cold read was
about a second and a 0.4 GB peak before (#71). The cached fold of a
whole game is 10 / 6.6 / 2.3 MB. Writing costs about 2 ms a board on the
token game's 100–260 KB boards (diff, apply, two canonical dumps) and
0.4 ms on the Seeker game's; re-encoding a pre-#78 record on read is
1.4 / 1.0 / 0.3 s. What is left of the streams is mostly not boards:
the Seeker game's 4.4 MB is `engine.perf` and log lines from its loop.

**Card ids across zones.** XMage keeps a card's id when it changes zone,
so a move is a remove and an add of the same id, never a new identity:
in the three streams, of 160 cards that left one zone and were in view
on the next board, 158 kept their id; the other two may be a same-named
card coinciding (99 more went where the board doesn't show — a library,
or a token ceasing to exist).

### Recorded games are re-encoded (#80, 2026-10-06)

Every game recorded before #78 and #76 still stores every board whole,
with every card's text: the bulk of what the volume, the bucket backfill
(#72) and every read of an old game carry. `python -m
fullpod_server.dbtool recompact [--home HOME] [--url URL] [--game ID]…
[--dry-run]` rewrites each finished game's `events.jsonl` into what the
writer makes today (`recompact.py`):

- **Which games.** Finished ones: the stream has its `game.finished` and
  the `games` index row doesn't say a session holds it. A parked game is
  left to its next finish (its resume reads the stream), and a stream
  with no full boards — written since #76 — is left alone.
- **Stripped under the rule its engine supported.** Each board is
  stripped with the rule of the session that recorded it: the engine pin
  in `game.created`, then each `game.resumed`. Only a pin in
  `board_text.FLAGS_OPPONENTS_PINS` (86f5db1, `pin/2026-10-06`) gets #79's
  rule; every other pin, and a record with none, gets #78's
  (`strip_printed(…, opponents_flagged=False)`: only the viewer's own
  unflagged permanents and same-name matches are vouched for), since
  before #79 an opponent's permanent was never flagged and an opponent's
  Forest under Urborg says {B} only in its rules. Pins are commits, not
  an order, so "86f5db1 or later" has to be a set; it never needs another
  pin, because a board that still carries printed text was written before
  #78, on an older pin, and stripping a board already stripped changes
  nothing under either rule. Misjudging a newer pin as older would cost
  bytes only: #78's rule drops a subset of what #79's drops.
- **Then encoded** per seat with `board_delta.encode`, digests included,
  as `EventStream.append` does. Every other line is copied byte for byte,
  and every board.state keeps its seq, ts, seat and the rest of its data
  — an unchanged board is kept as an empty delta, never dropped, so seqs
  stay what moves and reports point at.
- **Verified before anything is replaced.** The original and the rewrite
  are read side by side: each non-board line the same bytes, each board
  folded from the rewrite equal (canonical JSON) to the original's,
  folded and stripped, each digest the board's; then `summarize_game` of
  both equal, so the game's index row stays what it is (the tool never
  writes the store; `dbtool games` checks it afterwards). Any mismatch
  and the game is listed `failed` and left untouched.
- **Replaced atomically.** The rewrite is `events.jsonl.new`; the
  original is hard-linked to `events.jsonl.orig`, the rewrite renamed
  over `events.jsonl`, and the file's and directory's mtimes put back
  (the directory's is a scan's order and a backfilled row's `touched`). A
  stream that changed after it was read — the owner hid a finished game —
  is left alone for the next run. A game with an `.orig` is not converted
  again. `--dry-run` does everything but the rename.
- **Streamed**: a line at a time, holding only each seat's current board;
  the 92 MB record peaks at 46 MB of memory and takes 5 s.
- **The originals.** The `.orig` files stay until the bucket holds the
  converted streams. A conversion rewrites the game's index row, whose
  `gen` moves on, so the converted game is uploaded again (the bucket
  never carries an `.orig`: `production.md` step 5). `recompact
  --drop-originals [--game ID]…` then removes an `.orig` only where
  `GameArchive.stored_is_current` says the bucket's copy is exactly the
  directory here; a game whose copy is missing or older keeps it and is
  listed `kept`, and the command exits 1 until none is.
- **On `fullpod-dev`** (2026-10-06, a volume snapshot first, then
  `--dry-run`): of 253 games, 222 converted — **505.8 MB → 78.7 MB,
  84.4 % less** — and 31 skipped (24 parked, 6 with no full boards, 1
  not smaller), 0 failed. The first run was cut off when the box
  idle-stopped under it (an SSH session isn't HTTP traffic); the one
  game in flight kept its original beside an unverified `.new`, which
  was deleted, and the rerun skipped the 73 already converted. After
  the bucket backfill, `--drop-originals` removed all 222 `.orig`
  files: the volume's `games/` went from 784 MB to 376 MB (the rest is
  engine records, parked games' saved boards and the pilots' logs),
  and the converted 92 MB game (`5760aacd02d6`) now serves its whole
  stream — 4,274 events, 815 boards, every one a delta — as 2.5 MB.

Output is one line per game — `id  before  after  boards  ok|skipped|
failed: reason` — and the totals; exit 1 when any game failed. On the
three streams (local copies, a `game.finished` appended to the two that
never finished so they would be taken; all three on pins before #79):

| game | before | after | boards |
|---|---|---|---|
| `5760aacd02d6` | 91 924 284 | 2 533 376 | 815 |
| `5a452886bf45` | 53 228 640 | 4 374 433 | 4 768 |
| `c1974c78d44f` | 15 341 541 | 1 897 300 | 512 |
| total | 160 494 465 | 8 805 109 (−94.5 %) | |

the same bytes as #76's measurement above, read back through
`EventStream.load` and `BoardIndex` with every digest right, and each
summary equal to the original's.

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
- Boards are **recorded** at decision stops, not something to recompute
  on a phone. Since #76 a stop's board is stored as the change from the
  one before ("Boards are changesets"): folding those applies changes the
  engine made; it never works one out.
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
not buy on its own: smaller replays — those came from the keyframe split
below and then from storing boards as changesets (#76).

## The practical shape

1. **Split the stream for replays** — landed 2026-09-16:
   `GET /api/games/{id}/events?boards=0` and `GET /api/games/{id}/board?at=`;
   the replay fetches the current stop's keyframe and prefetches the next
   (`Replay.tsx`). Measured on `28b3eaca51ad`: 1.07 MB → 182 KB first
   paint, ~1.8 KB per keyframe while scrubbing. Live play unchanged.
   Retired from the replay by #76: with boards stored as changesets the
   whole stream is the small download, folded locally, and scrubbing
   fetches nothing; `?boards=0` and `/board?at=` stay for API and share
   consumers (`/board` now folds). The original plan, for the record:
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
token game showed it was not, for memory and reads ("Why a stream
reaches 53–92 MB" above), and boards are changesets now (#76).

## Numbers to hold it to

- A 20-turn game's replay first paint: the whole file (1–5 MB) before
  step 1, ~100 KB + one 5–10 KB keyframe after it; since #76 the whole
  stream with its boards as changesets — 1.9–4.4 MB for the three
  largest games on `fullpod-dev`, which were 15–92 MB.
- The engine record: 1.7 MB → ~100 KB after step 2.
- FPN for a 24-turn 1v1: ~150 lines, ~8 KB.
