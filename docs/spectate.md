# Spectate: live public games and their recent history, one viewer that scrubs the past and plays live at the edge (2026-09-18)

Owner: "spectating a game is fun, and replay is interesting … merge
replay and spectating to let people go back in time and replay up to the
current moment, while when you are caught up it should play live, sort of
like Twitch." Code: `routes/spectate.py`, `redact` in `routes/games.py`,
`Replay.tsx` (the one viewer), the Spectate tab in `Lobby.tsx`.

## A listing, not a reading rule

Before this, a live game could only be watched by table code
(`multiplayer-pods.md` "Spectators by code") and a solo game had no code
at all; a replay was reached from History, People, a report, or a share
link. What was missing was a place to *find* a game. Who may read one is
unchanged: `may_see` (a public game: anyone, signed in or not; a private
one: its participants, the code's spectators, the owner) and
`history_visible` for the record on disk (`share-replays.md` "Two rules,
kept apart").

`GET /api/spectate?limit=` → `{live: [GameSummary], recent:
[GameSummary]}`:

- **live** — public games the server is running now, newest first
  (`list_games` over the `games` index, `production.md` step 4, kept to
  the registry's running ids).
- **recent** — public games that finished with a result and at least one
  turn played, newest first. A game any participant **hid**
  (`hidden_games`, `share-replays.md`) stays out: it is still readable by
  its link, but nobody who sat at it is putting it on the front page.
  Aborted games and games that never reached a turn are not worth a row.

Rows carry no spend (`usd` is 0) and no `hidden` flag — this is what a
visitor sees, whoever asks; the owner's `all=` view stays on History.
Because the lists are the same for everyone, one walk of the index
answers every viewer for `SPECTATE_TTL_S` (10 s), or until the index
changes (`shared_read.py`, #132): a request never walks every public game
itself.

## The Spectate tab

The lobby's sixth tab: **Live now** and **Recently finished**, the same
`GameList` rows as History in a `spectating` mode — the host is named
(their label and deck; "Host" when they never set a name) instead of
"you", a finished row says who won instead of won/lost, and the action is
**Watch** (primary on a live row). The share and report glyphs stay. The list is
re-read every 10 s while the tab is open. `#spectate/<game_id>` opens the
viewer; closing it returns to the tab.

## One viewer, two modes

`Replay.tsx` is the viewer for both. On open it reads the stream, boards
as changesets it folds itself (`replay-notation.md` "Boards are
changesets"; scrubbing fetches nothing), and the game's info;
`info.live` and no `game.finished` on the stream means **live**.

- **The live edge.** A live game opens at its last stop and the cursor
  follows the tail: each poll's new stops carry it along, with the same
  motion a step forward plays. The top bar says **● live**; Play is
  disabled ("caught up — the game plays as it happens").
- **Behind.** Scrubbing back — ‹, the slider, a turn button, ← — leaves
  the edge. The timeline is the replay's over what has happened so far;
  the tail keeps growing (the readout's denominator moves) without moving
  the cursor. The top bar offers **▶ Live**, which jumps to the latest
  stop. Play from a past point runs at the chosen speed until it reaches
  the tail; the end of the timeline on a live game *is* live, so it stays
  there. Reaching the last stop by any means is the edge again (`atEdge`
  is derived: live and cursor on the last stop, nothing to get out of
  sync).
- **Over.** When `game.finished` arrives — or the info read says the game
  no longer runs (an interrupted game has no `game.finished`) — polling
  stops and the viewer is the replay of a finished game: the tail just
  stopped growing. No reload, no mode switch the viewer notices. A game
  opened from Recent is this from the start. On `game.finished` the
  stream is read once more from the start: a finished record reads
  whole, hands and all, and its deltas don't fold onto the redacted
  boards a spectator had.

**The tail is polled, not pushed.** Every 2 s while the tab is visible,
`GET …/events?since=<last seq + 1>` (a handful of events, their boards
deltas onto the ones already folded); every fifth poll re-asks the info
read whether the game still runs. Polling rather than the game socket so a
**share link** — no account, no socket — plays live exactly the same way
(`#share/<id>` renders this viewer; "reload to catch up" is gone). A
socket for signed-in spectators is a later refinement, not a design
change: the viewer's state machine doesn't care how events arrive.

**Point of view.** As the replay: any human seat that recorded boards,
switchable. A spectator has no claim to "You": the default is the first
seat with boards (the host's, labelled by their name) unless a link named
one. Switching seats keeps the edge if you were on it.

## What a spectator can see — and scrubbing back never shows more

The socket always stripped other humans' hands for a spectator and turned
their `decision.requested` into a `decision.waiting` marker (the options
would name the hand). The REST reads — `/events`, `/board?at=`, and their
`/api/share/` twins — did **not**: a spectator or a share link on a
*running* game could read every seat's hand from the keyframes. That
rule now lives in one place, `redact(event, seat, human_seats)` in
`routes/games.py`, and applies to the socket and to every read of a game
that is **not finished** — running, paused, parked by the server, or
crashed (#111): a paused game is resumed and played on, so a guest who
pauses (any seat may) or a share link read after a promotion parks the
game sees what a running game shows them. Your own seat's boards and
decisions pass; another human's board keeps the table (public) but loses `hand` and
`is_you` — a stored delta every hand change and its digest, so a
spectator's fold is that board at every seq (#76) — its face-down cards'
names (a foretold card is the bare "Foretell", #83, `board-ui.md`
"Face-down cards"), and its `looked_at`;
their `decision.requested` becomes `decision.waiting {seat,
kind, request_id}`, and their `decision.taken` keeps only its
`request_id` and `hidden: true` — a tutor's, a library search's or a
mulligan's answer is labelled with the card it took, so the log leaves
another person's picks out and shows what they did through the engine's
own lines (#113). An AI seat's `decision.taken` is hidden the same way
for every reader (#123): an LLM pilot's names the card it tutored,
bottomed or put on top, and nothing on the event says which picks were
public, so none is shown — the engine's lines say what it did (XMage's
CPU seats record no `decision.taken`). Its `ai.thought`, the pilot's
reasoning, which can name its hand, is dropped until the game is over,
and so is its `ai.gameplan` (#126): the seat may be playing one of a
player's own decks, whose plan is that player's. Another seat's loop
banner and loop events are not sent, and its "Repeat ×N" lines arrive
with the count only — the round's step labels and the loop's card stay
with that seat (#126).
A line the engine says to one seat ("Couldn't pay for
…", which names a hand card) is `private` and goes to that seat only. The
game's `seed` and `deck_hashes` leave `game.created` and `game.resumed`
for every seat, your own included — the engine shuffles from the seed, so
with the decklists it is every library's order; the reader gets `seeded`
(what the Pause button asks), History's rows say `seed: null` until the
game is over, and a resume reads the seed from the record on disk. So
going back in time shows a spectator exactly what watching live did.

A **finished** game's record (one with its `game.finished`) is read
whole, as the replay always has, and so is any record for the box owner
reading a game they have no seat in (`whole_record`: the owner reproduces
problems from it; at their own table they play by its rules). A review
reads the record whole too, so it waits for the game to be over (`409`
for a paused one). Whole means what `share-replays.md` says: hidden
information is whatever that seat's recorded board already hid from the
other players — after the game, a replay from any seat shows that seat's
hand. The test fixture driver
(`tests/scripted_game.py`) stamps its board with a seat for the same
reason the XMage driver does; without one the rule has nothing to key on.

## Tests

- `tests/test_spectate.py`: the listing (public only; aborted, turnless,
  paused and participant-hidden games left out; the owner sees the same
  list) and, on the scripted driver, that a live game lists, that the
  host's REST read keeps their hand while a stranger's — signed in or
  through `/api/share/` — is hand-less with the host's question a marker,
  and that the finished record is read whole. On a two-person table
  (`helpers.TwoHumans`): a game a guest pauses, one the server parks and
  one whose driver crashed read no more of the host's hand, scry, pick or
  seed — events, every board, info, share twins — than while it ran; the
  owner unseated reads a paused one whole; another person's
  `decision.taken` and the seed are hidden on the REST read, the socket's
  catch-up and a share read; a seat's system line is `private`.
- `tests/e2e/spectate_in_browser.py` (Playwright Firefox, the built
  engine, ~60 s; not collected): a friend's page finds the game on the
  tab, Watch opens at the edge, the readout moves on its own, ‹ leaves the
  edge and ▶ Live returns, a signed-out share link is live with no hand
  shown, and both pages become a plain replay when the game ends.

## Known limits

- Two-second polling is the latency; a 15-minute tab in the background
  polls nothing and catches up on return (one `since=` read).
- The live list is the whole game-dir scan filtered to running ids — fine
  at tens of games; index the registry directly if it ever isn't.
- No chat, reactions, viewer counts, or "someone you follow went live";
  no invitation to watch a private game (`share-replays.md` "Known
  limits"); no signed-out Spectate tab — only the viewer is open, only for
  public games, as `#share/` already was.
