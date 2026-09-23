# A seat is identified by an id everywhere, never by the name a person reads

Half of report `fe89b4428f` is fixed: seat labels are unique within a game
(`unique_labels`, `docs/ai-opponents.md` "Names"), so a pod with the same
opponent deck in two seats no longer gives both the same name, and the
table stops duplicating boards. That makes the invariant *true*. What is
left is to stop **depending** on it — a display string is a name, and the
identity should be an id in both directions from the client.

## Why it still matters, with the labels unique

- A stream already recorded keeps its labels. matt's game is still two
  seats called "Skrelv, Defector Mite (CPU)", and Replay renders the same
  `Table`, so opening a seat up close in that replay still strands a board
  in the DOM. Only a key that cannot collide fixes an old record.
- The invariant is enforced in exactly one function and relied on in about
  ten places across three languages, none of which say so. The next person
  to build a label — a rename, a spectator's display name, a shortened
  label on a phone — has no way to know.

## Client: carry the seat id on the board

`BoardPlayer` has `name` and nothing else; `make_prettifier` replaced the
engine username in place, so there is no id left to key on. Wanted:

- `seat_loop.emit_board` adds `seat` (the stream seat id — "You", "P2",
  "AI-1") to each board player, and `game.created` gains `seat_users`
  (seat id → engine username) so `o.ref.player`, which is a username, can
  be joined back to a seat without going through the label.
- Then, by id rather than by `p.name`: the ring and rail keys
  (`Board.tsx:1199`, `:1226`), `focus` (`:1191`), `zone.player`,
  `useDecision.playerTargets` and its `defenders` twin (the map that today
  silently keeps the *last* option with a given label), `seatMats`
  (`mats.ts:85`), `commanderDamageTaken`, and `shortcuts.tsx`'s ring.
- `useGameRecord.ts` can drop its `labels.display[p.name]` re-map at the
  same time: the server already prettified that name, so the map is a
  no-op on every board that came through `make_prettifier`.

## Engine: the host should not take a name at all (owner, 2026-09-23)

Same rule one layer down — "make sure we never use name in the engine".
The seat host addresses seats by the engine username, in `LinkedHashMap`s
whose `put` overwrites in silence, at `pin/2026-09-23a`:

- [`GameHost.java:107` `Map<String, Seat> seatsByName`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L107),
  filled at [`:223`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L223),
  read by [`seat(String name)`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L576)
  — every verb of the host API goes through it (`awaitDecision`, `state`,
  `chooseAction`, `takeBack`), and `seatNames()`
  ([`:324`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L324))
  would report one seat short rather than raise.
- [`Map<String, ComputerPlayer6> cpus`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L150)
  the same way.
- The snapshot resume matches saved players to seats **by name**:
  [`byName`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L255)
  at `:255`, looked up at [`:261`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L261).
  A duplicate would hand two seats one saved board, and the guard at
  [`:298`](https://github.com/narfman0/mage/blob/02918e6579b7a1d7596d1bf64f0133d8f8772096/Mage.Player.Seat/src/main/java/mage/player/seat/GameHost.java#L298)
  ("every player in the snapshot needs a seat") would still pass, because
  the player it lost was never a key.

The shape: `SeatSpec` carries the stream seat id, the host keys on that,
and the username stays what XMage prints in its own log and nothing else.
A snapshot then needs the id recorded with it (today it has only player
names), so the resume path is the part to design first — a saved board
from before the change still names players, and
`docs/save-resume.md` has to keep reading it. Until then, the cheap half
is to make a colliding `put` throw rather than overwrite.

Upstream core is not the risk: it keys players by `UUID` throughout (no
`Map<String, Player>` under `Mage/src/main/java`).

Engine-surface change (`docs/engine-ui-surface.md`): one at a time, its own
`engine/mage` clone, pinned and tagged like any fork commit.
