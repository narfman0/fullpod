# Two seats with the same label are one identity, and the table keeps a stale board for every focus

Report `fe89b4428f` (matt, fullpod-dev, game `1a4b4490c66f`, 2026-09-23):
"There's an apparent visual bug where if you highlight an opponent to focus
on their board state, when you go back to the Table view it has duplicated
the opponent's board state." Expected: "The Table view should only show each
opponent once." His screenshot has seven boards — six of them the same
Skrelv seat.

## What the record says

Matt's pod ran two AI seats off the same deck:

    seat_labels: You "matt", AI-1 "Skrelv, Defector Mite (CPU)",
                 AI-2 "Skrelv, Defector Mite (CPU)", AI-3 "Anhelo, the Painter (CPU)"

`ai_label` (`xmage_game.py`) names an AI seat after its commander and
nothing makes that unique, so picking the same opponent deck twice in the
wizard gives two seats one name. The engine usernames stay distinct
(`CPU1-1a4b44`, `CPU2-1a4b44`), but `make_prettifier` rewrites every string
in every event, so `board.state` arrives at the client already carrying the
label — the report's own board window reads

    [("matt",0), ("Anhelo, the Painter (CPU)",1),
     ("Skrelv, Defector Mite (CPU)",2), ("Skrelv, Defector Mite (CPU)",3)]

and `BoardPlayer` has no other field that tells the two apart. From there
`p.name` is the client's seat identity everywhere.

## Why the boards pile up

`Table` (`Board.tsx`) renders the ring as `opponents.map(p => <SeatTile
key={p.name} …>)`, so two seats share a React key. Focusing a seat swaps
the whole subtree for `.table-focus`, which reconciles the ring's children
through `mapRemainingChildren` — a `Map` keyed by key, where the second
duplicate **overwrites the first**. The stranded fiber is never in the map,
so it never reaches the `existingChildren.forEach(deleteChild)` at the end
of `reconcileChildrenArray` and **its DOM node is left in the document**
(react-dom 18.3.1, `cjs/react-dom.development.js:13185`). One dead board
per focus, for ever, never updating again.

Reproduced standalone (react/react-dom 18.3.1 UMD, headless Firefox, the
board above, focus → back in a loop):

    after render:  .seat-tile in DOM = 3
    round trip 1:  .seat-tile in DOM = 4
    round trip 2:  .seat-tile in DOM = 5
    round trip 3:  .seat-tile in DOM = 6   ← matt's screenshot
    …

## The same collision, in things that are not cosmetic

The duplicate key is the visible half. The identity is used to *answer the
engine*:

- `useDecision.playerTargets` is `Map<displayName, DecisionOption>` and does
  `m.set(shown, o)` per option, so of two seats with one label **the last
  one wins**: both tiles light as targetable when one may be legal, and
  tapping either sends the other's option id. Same line for `defenders`, so
  a pod attack can be assigned to the wrong player. This is a rules-facing
  wrong answer, not a redraw.
- `Board.tsx` `focused = board.find(p => p.name === focus.player)` always
  resolves to the first of the two: the second Skrelv seat can never be
  opened up close. Its focus-view rail then filters `p.name !== focused.name`
  and drops *both*, so the rail is one seat short.
- `commanderDamageTaken`, `lifeTicks`, the zone viewer's `{player}`,
  `matLookup` (`seatMats` keys by label), and `shortcuts.tsx`'s
  `ring: ringOrder(board).map(p => p.name)` all key by the same string.
- Server side, `goldens.py` builds `seat_of_label = {v: k for k, v in
  seat_labels.items()}` — with a collision both engine players resolve to
  one seat id and the capture silently takes the wrong `.dck`. `review.py`'s
  transcript names both seats identically, and so does every log line and
  every option label a pilot reads.
- Nothing is specific to AI seats: `human_label` is whatever a player typed
  (24 chars), so two guests with one name, or a guest named after an
  opponent's commander, collide the same way.

## The shape of the fix

1. **Make a seat label unique within a game, where labels are made.** In
   `XMageGame._plan_seats`, disambiguate across the whole set — human,
   guests, AI — after `ai_label` and the typed names are in hand. That is
   one small change that fixes the client, the targeting, the mats, the
   goldens capture, the review transcript and the pilot prompts at once,
   because everything downstream reads `seat_labels` / `display`. Decide
   what the second one is called (`… (CPU) 2`? the seat id?) — it is
   user-visible in the log and on the tile.
2. **Stop treating a display string as identity in the client**, so a
   collision can never strand DOM again: give the ring a key that cannot
   repeat, and carry a real seat id on `BoardPlayer` for `focus`,
   `playerTargets`, mats and the keyboard ring. `board.state` does not have
   one today — `make_prettifier` rewrites the engine username in place —
   so this needs a field the rewrite leaves alone (`_RAW_KEYS`) or a seat
   id added on emit.
3. Matt's game keeps its labels: the stream is the record. (1) fixes new
   games only, which is why (2) matters — and why `reports close` on
   `fe89b4428f` should say the pod he played still reads that way.

Note while in `useGameRecord.ts`: `board` re-maps `labels.display[p.name]`
over a name the server already prettified, so that map is a no-op on every
board that comes from `make_prettifier`.

## The engine keys seats by name too (checked 2026-09-23)

XMage never sees a display label — the rewrite is a `EventStream` rewrite,
so the engine only ever knows the username the server made for the seat.
But the fork's host does key by that name, in `LinkedHashMap`s whose `put`
overwrites in silence, at `pin/2026-09-23a`:

- [`GameHost.java:107` `Map<String, Seat> seatsByName`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L107),
  filled at [`:223`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L223)
  and read by [`seat(String name)`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L576),
  which every verb of the host API goes through (`awaitDecision`, `state`,
  `chooseAction`, `takeBack`). Two seats with one name = one `Seat`: the
  other is unreachable, and every question and answer meant for it drives
  the survivor. `seatNames()` ([`:324`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L324))
  would report one seat short rather than raise.
- [`Map<String, ComputerPlayer6> cpus`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L150)
  the same way, so a CPU's think hooks would land on one of the two.
- Worst, the snapshot resume matches saved players to seats **by name**:
  [`byName`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L255)
  at `:255`, looked up at [`:261`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L261).
  A duplicate collapses two saved players into one, two seats are handed
  the same board, and the guard at [`:298`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L298)
  ("every player in the snapshot needs a seat") passes, because the lost
  player was never a key.

What keeps all of that safe is `_assemble_seats`: `You-<suffix>`,
`P<i>-<suffix>`, `AI<i>-<suffix>`, `CPU<i>-<suffix>` — distinct prefixes,
one suffix per game, so usernames cannot collide. Upstream core is not the
risk (it keys players by `UUID` throughout; no `Map<String, Player>` in
`Mage/src/main/java`). So the invariant this whole report is about —
**a seat's name is unique within a game** — is already load-bearing one
layer below the client, and nothing asserts it there either. If (1) above
makes labels unique, consider making the host say so: `seatsByName.put`
returning non-null is a programming error, not a game state.
