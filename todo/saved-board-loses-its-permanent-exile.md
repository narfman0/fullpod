# A game resumed from its saved board in a fresh engine process has no permanent exile zone, so the first plain exile after the resume throws and rolls the step back

Report `9f057f201a` (matt, 2026-09-28, game `659e507263eb`, a Free
practice pod, turn 25): "I have cast Aminatou's Augury and revealed Imoti,
Celebrant of Bounty. When I try to cast Imoti from exile I get a game error
and it reverts back to the state right before I cast Aminatou's Augury."
Expected: "I should be able to cast Imoti from exile."

Lane: **engine** (a fork commit in `engine/mage`; local-only, serial).

## What happened

The stream says it plainly, twice (seq 1633 and 1745):

```
matt casts Imoti, Celebrant of Bounty [d57] from exile zone
matt - Ability triggers: Imoti, Celebrant of Bounty [d57] - cascade (…)
Auto-restored to T25.M2 due game error: java.lang.NullPointerException:
  Cannot invoke "mage.game.ExileZone.add(mage.cards.Card)" because the
  return value of "mage.game.Exile.getPermanentExile()" is null
```

Casting Imoti from Augury's exile was fine — the failure is cascade
*resolving*: it exiles cards off the top with no named zone, and
`ZonesHandler.placeInDestinationZone` puts such a card in
`game.getExile().getPermanentExile()`, which came back null. XMage caught
the NPE and did what it does on a game error, restore the state saved at
the start of the step (`T25.M2`, the postcombat main), which is why the
reporter saw the Augury back in hand. Matt hit it, re-cast the Augury,
picked Imoti again, hit it again, and reported.

## Why the permanent exile is missing

`Mage/src/main/java/mage/game/Exile.java` (upstream, unchanged in the fork):

```java
private static final UUID PERMANENT = UUID.randomUUID();
private final Map<UUID, ExileZone> exileZones = new LinkedHashMap<>();
public Exile() { createZone(PERMANENT, "Permanent"); }
public ExileZone getPermanentExile() { return exileZones.get(PERMANENT); }
```

The key of the permanent zone is a `static` drawn **at random once per
JVM**, and `Exile` is `Serializable` with the map — keys included — while
the static is not. A saved board (`mage.player.seat.Snapshot`, Java
serialization of the whole `Game`, `docs/save-resume.md` "Snapshots")
written by one engine process and read by the next therefore carries the
permanent zone under the *old* process's key; the new process asks for it
under its own and gets null. Every other route to an `Exile` keeps the key
— the copy constructor copies the map, rollback copies the state, a resume
inside the same process deserializes against the same static — so this is
the only way `getPermanentExile()` can be null, and it is exactly what
happened here:

- `game.created` 2026-09-27 23:54 UTC under pin `c40bafa9` (2026-09-26b).
- `game.parked` 01:05 ("nobody came back") → `game.resumed` 11:49,
  `from_snapshot: true`, "Resumed from the saved board — turn 20".
- `game.parked` 13:10 → `game.resumed` 16:33 UTC, `from_snapshot: true`,
  same pin. Three idle hours in between: the box autostops when nothing
  runs (`docs/deploy-fly.md` "Idle → $0"), so this resume read a file the
  previous JVM wrote. `status` this morning said "engine warming" for the
  same reason.
- 16:45 and 16:46 UTC: the two cascades, the two NPEs, the two restores.

Nothing earlier in the resumed session exiled to the permanent zone
(Augury exiles to its own named zone, Treasures and fetches go to the
graveyard), so the first plain exile after the resume was cascade. It
would equally have been a Swords to Plowshares, a commander sent to exile,
an "exile it instead" replacement — anything with no source-specific zone.
The board is otherwise whole, which is why the game played on for an hour
before anything noticed.

Same pin both times, so this is not the cross-pin question in
`todo/resume-across-an-engine-pin.md`: it is every CPU game that parks and
comes back after the engine process restarts, which on Fly is every game
parked across an idle stop or a code promotion. `todo/snapshot-every-game.md`
would extend the saved-board route to every game and so this defect to
every parked game.

## The fix

One fork commit on `fullpod`, pinned as usual (`docs/engine-fork.md`):

1. **Make the permanent zone's key a constant.** `PERMANENT = UUID.fromString("…")`
   (or `UUID.nameUUIDFromBytes("permanent-exile")`) in `Exile.java`, so
   every process agrees on the key. Small, in core, and the kind of thing
   that could go upstream (`todo/engine-fork-core-surface-is-the-refresh-cost.md`).
2. **Heal boards saved before the constant.** A `readObject` on `Exile` (or a
   check in `GameImpl.readObject`, which already rebuilds transient state)
   that, when `exileZones` has no entry under `PERMANENT`, re-keys the zone
   whose name is `"Permanent - Exile"` to `PERMANENT` — or, failing that,
   creates an empty one. Without this the snapshots already on
   `fullpod-dev`'s volume stay broken until each game reaches a fresh save.
3. **Look for siblings.** `grep -rn "static final UUID .*randomUUID" Mage/src`
   for any other per-process id used as a key inside serialized game state,
   and treat each the same way.

## Verify

- Harness (`Mage.Player.Seat`, `SnapshotResumeTest`): the existing test
  resumes in a fresh *host* but the same JVM, where the static matches, so it
  cannot see this. Add a case that reads a snapshot written by another
  process — the cheap way is a checked-in fixture (the bears duel is 82 KB)
  recorded once, resumed, and then made to exile a card with no named zone
  (a cascade, or any "exile target" effect) without a game error; the fix in
  (2) is what makes an old fixture pass, and (1) is what keeps a new one
  passing.
- On the box: park a CPU game, `fly machine stop` / wait for the autostop,
  resume, cast something that exiles. `Auto-restored … due game error` must
  not appear in the stream.
- `reports done 9f057f201a --sha <sha> --what "Games resumed from a saved
  board after the engine restarted lost their exile zone; cascade and every
  other plain exile threw and rolled the step back. Fixed."`
