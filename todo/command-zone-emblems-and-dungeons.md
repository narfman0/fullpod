# Emblems and dungeons in the command zone

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).
`PlayerView.commandList` holds every command-zone object — `CommanderView`,
`EmblemView`, `DungeonView`, `PlaneView` — and `Views.commandZone` renders
commanders only (from the game, with cast count, tax and damage dealt:
`board-ui.md` "The command zone").

What that loses: a planeswalker's emblem ("Creatures you control get
+2/+2", "you have no maximum hand size") is a permanent rule of the game
with no card on the board to read it from — the log said it once, then
it is gone; a dungeon (venture, CLB precons) has a current room and a
next one the person has to remember; an emblem with an activated ability
(Chandra's, "may cast it") is a playable the `select` renderer can't find
in any view and logs as "playable object not in the view". Planes are
n/a (no Planechase).

## What to build

`Views.commandZone` returns, after the commanders, one entry per emblem
and dungeon on the player's `commandList`: `{kind: "emblem"|"dungeon",
id, name, rules}`; for a dungeon the rules already mark the current room
(`ICON_DUNGEON_ROOM_CURRENT` / `_NEXT` hint prefixes — split them the way
`todo/rules-hints-as-their-own-field.md` splits hints). `findCardView`
learns the command list's non-commander objects so an emblem's ability
is a normal `activate` choice with a ref.

Client: the command zone cell (`board-ui.md` "The command zone") shows
emblems as text-only cards (there is no printed card; the "text-only
fallback mode" already draws one) and a dungeon as its name with the
current room highlighted; the sheet shows the full rules. Pilot:
`render_situation` lists emblems under the player head line.

`BoardPlayer.commanders` stays as is; add `command_zone` beside it rather
than widen the commander type. A `Views` commit and pin, the client cell,
a scenario golden that makes an emblem (any planeswalker ultimate with a
small deck — `docs/engine.md` "A scenario golden").
