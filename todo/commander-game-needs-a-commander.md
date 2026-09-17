# Commander games: reject a deck with no commander

Two reports from one player, one root cause: `f99f3bc05f` ("I couldn't
play my commander. He wasn't in my hand or anywhere I could get him
out") and `d85d02cf79` ("A deck should have a commander selected to be
eligible for commander -.-"). Game `6d4c31a4e3ce` started as "Commander
(3 players)" with deck `Chaos Incarnate` (hash `f802af9748b670c5`)
whose `.dck` has a `NAME:` and 100 mainboard cards but no commander
block (`docs/decks.md`). The board came up at life 0 and the first
prompt was "Select a starting player"; the player never had a commander
to cast. Game `d4f5082bbb84` is the same deck and the same complaint.

`POST /api/games` (and a pod table's seat) should refuse a Commander
game when a seat's deck has no commander, with a clear message; or the
deck save should warn the way `decks.validate()` already does for size
and colour identity. Pick one place — the report is the user-visible
half.
