# Share replays: follow people, public histories, a link for anyone (2026-09-17, share links 2026-09-18)

A finished game is something you can show someone. People follow each
other; the People tab lists who you follow with their games, and a replay
opens from that person's seat. History is public by default and an
account can make it private; a participant can hide one game.

## Two rules, kept apart

- **Reading** a game — opening it, its events, a board, the replay — is
  the game's own `visibility` (public | private), the host's decision,
  already recorded on the stream (`multiplayer-pods.md` "Visibility").
  Following changes nothing here: a public game was readable by any
  signed-in account before and still is; a private one is its
  participants' and the owner's.
- **Listing** a game in someone's history is this record's rule
  (`social.listed_for`): the person and the owner see everything (rows
  carry `hidden` so the person can undo it); anyone else sees the games
  they sat at with the person, plus — when the person's
  `history_visibility` is `public` — the person's public games minus the
  ones they hid. A private account lists nothing else, and
  `GET /api/users/{id}/games` says so (`visibility: private`) rather than
  pretending the person has no games.

So "hide" is a participant's tool (a guest can't make the host's game
private, but can leave it out of their own listing), and "make my history
private" is an account's; neither changes what a replay link opens.
Reading is never acting, either: a public game is readable by anyone, but
only its own people (the owner, the creator, a seated guest) resume it and
only its host or the owner deletes its history — anyone else gets the 404 a
private game gives them (`api.md`). A guest who wants it gone hides it, and
History shows the delete × only to the creator and the owner.

## Data

- `follows/<follower>:<followee>` documents `{follower, followee,
  created}` (`social.FollowStore`). Following is a bookmark: no approval,
  nothing on the followed side, idempotent both ways.
- On the user document: `history_visibility` (absent = public) and
  `hidden_games` (a sorted list of game ids), both via `UserStore`.
- `/api/me` carries `history_visibility`; `GET /api/games` rows carry
  `hidden` for your own listing.

## API (`routes/people.py`)

| route | |
|---|---|
| `GET /api/people` | `{following: [Person], played_with: [Person]}` — who you follow, and everyone who sat at a table with you (from your games' `seat_people`) |
| `GET /api/people/search?q=` | accounts by display name (substring, case-insensitive; never yourself; `[]` for a blank query; never an account with no name, or one whose name is still its email's local-part) |
| `POST` / `DELETE /api/users/{id}/follow` | `{user_id, following}`; `400` for yourself, `404` for an unknown id; idempotent |
| `GET /api/users/{id}/games?limit=` | `{user: Person, visibility, games: [GameSummary]}` under the listing rule above |
| `POST /api/me/history-visibility` | `{visibility: public\|private}` → `{history_visibility}` |
| `POST /api/games/{id}/hide` | participant: `{hidden}` → `{game_id, hidden}` |

`Person` is `{user_id, name, history_visibility, following}` — no email,
no role.

A new account has no display name until it picks one (the lobby's "Your
name", `POST /api/me`); the People tab says so while it is blank. Accounts
made before that were named after their email's local-part, and search
skips any account whose name still is (`auth.name_is_email`) — otherwise
a stranger could page through `?q=a`, `?q=e`, … and collect them. Their
rows are not renamed: the name stays theirs, shown at tables as before,
and picking any other name makes them findable. The cost is that someone
who chose their own local-part as a name cannot be found by it.

## Client

- The lobby's fifth tab, **People** (`People.tsx`): a name search, who you
  follow, "Played with" (the people from your games you don't follow
  yet), and one person's games on tap, rendered by the same `GameList` as
  History with `povFor` = that person, so Replay opens
  `#replay/<id>?pov=<their seat>` (`seatOf` finds the seat by
  `seat_people`).
- History rows: a `follow` link after each other human seat whose
  account you don't follow yet; a `Hide` / `Unhide` action on your own
  rows and a `hidden` badge.
- Account sheet: "Your history" — public or private, one button.
- The tab labels shortened ("Decks") so five fit at 390 px; history rows
  wrap their actions under the text on phones, as report rows already
  did.

## Share links: a public game, no account (owner decision, 2026-09-18)

A friend outside the app should be able to open one URL and watch what
happened — the point of a replay is that it's something you can show
someone, and until now that someone had to already have (or make) a Full
Pod account first. This is the one deliberate exception to "sign-in is
always required" (`soft-launch-auth.md`): a **public** game's replay reads
with no cookie at all.

- **The id is the link.** A game id is already `uuid.uuid4().hex[:12]`
  (`game.py`) — unguessable, so no separate token to mint, store, revoke, or
  leak. The share glyph (History, someone else's games on the People tab,
  the Spectate rows, the game header, and since 2026-09-20 the replay's
  own header, `#share/` views included; hidden for a private game) copies
  `<origin>/#share/<game_id>` — one `ShareButton` (`web/src/share.tsx`,
  `board-ui.md` "Glyphs").
- **Only public.** `may_see`/`history_visible` (`routes/games.py`) already
  let *any signed-in account* read a public game; the change is dropping
  "signed-in" for that one case — `may_see` returns `True` for a public
  game before it even looks at who's asking. A private game 404s a
  signed-out request exactly as it already 404s a stranger's account: the
  id is not theirs to confirm either way. Nothing about what a public game
  reveals changes — hidden information is still whatever that seat's
  recorded board already hid from the other players.
- **Live or over** (owner decision, 2026-09-18: a link to a game in
  progress should just work). A running public game reads the same way —
  the stream so far, hands of seats that aren't yours stripped while it
  runs (`spectate.md` "What a spectator can see"). What opens is the one
  viewer (`spectate.md`): live at the edge, scrubbable back, a replay once
  the game ends. "Copy link" shows on any public row with a turn played,
  live rows included.
- **Where it lives.** `routes/share.py`: `GET /api/share/games/{id}`
  (+ `/events`, `/board?at=`), thin wrappers around the same
  `_game_info_data` / `_game_events_data` / `_game_board_data` the
  authenticated routes call, now parameterized on `ident: Identity | None`.
  `app.py`'s `PUBLIC_API` exempts the `/api/share/` prefix (and
  `/api/cards/by-name/`, so card images and oracle text still render for a
  signed-out viewer) from the session middleware. No other route changed
  its auth requirement.
- **What a read costs** (#126, #128, #130). A large record costs real CPU to read:
  every `/events` parses, redacts and delta-encodes the whole stream (0.7 s
  and 4 MB out for a 20 MB record). A finished game is read whole by
  everyone, so its body is the same bytes for every reader and is encoded
  once (`replay_cache.py`): only the first load (`since=0`) is kept —
  a `?since=` tail is a few events, cheap to make, and keying on it let
  every distinct value add an entry, a 4000-digit one included (#128) —
  keyed by the game, `boards` and the record's generation — a game in memory by its last
  event, one on disk by its `events.jsonl`'s inode, size and mtime, so any
  write to the record (a visibility change, a recompact, a re-fetch) is a
  new key — at most 32 MB and 256 of them, least recently read out
  first. An unfinished game's body is redacted for its reader and is
  never kept. `since` is clamped to the stream's end before it is used.
  **One gate** (`read_gate.py`, #130). Every read that costs a whole
  record — an events read from disk; one of a game in memory of more
  than `LIVE_TAIL_EVENTS` (200) events (`since=1` is the whole record);
  a board read whose fold isn't cached (a record on disk, a live game the
  cached fold is more than 200 events behind); a game socket's join with
  a backlog that long (a page load is `since=0`) or a `board.sync` that
  folds that much — is admitted by `read_gate.admit` and nowhere else:
  - *Charged, every reader.* Signed out, to the address (`client_ip`:
    Fly-Client-IP on Fly, an IPv6 address by its /64),
    `SHARE_READS_PER_HOUR` (120). Signed in, to the account, by whether
    it has a seat in the game: `SEATED_READS_PER_HOUR` (300 — a player
    reloads their own game) or `STRANGER_READS_PER_HOUR` (120). The
    store-backed limiter the sign-in routes use counts them; past it the
    read is `429` (the socket closes `4429`) and writes no counter. The
    owner is never charged.
  - *One at a time per reader.* A reader holds at most one costly read in
    flight or waiting for the encode slot; a second is refused at once
    (before it is charged), not queued. No reader holds more than one
    place in the queue, so the box-wide queue is fair per reader, and a
    flood from one account or address waits behind nobody but itself.
  - *Off the loop, one at a time box-wide.* The read parses, redacts,
    folds and encodes in a thread, holding the encode slot
    (`ENCODES_AT_ONCE`): it is pure Python and holds the GIL, so many at
    once starve the loop and the games being played. A socket's long
    backlog is encoded a chunk (`BACKLOG_CHUNK`, 500 events) per turn of
    the slot, and sent yielding to the loop every 50 frames.
  What stays free: a kept body; a live viewer's 2 s `?since=` tail; a
  board from a cached fold; a socket reconnect, whose tail is a few
  events (the board's reconnect sends `sync=0`: it has its bases, so
  nothing is folded for it); and the info read, which reads a fold kept
  beside a live stream (`games.InfoFold`, extended by what is new) or,
  for a record on disk, its kept summary and the last line of its file
  (`last_seq_of`). Opening a replay is one costly read: its events and
  info reads go out together and never stand in each other's way.
  The summary a disk read checks visibility with (`summarize_game`) still
  parses the file on its first read, in a thread outside the gate; it is
  kept per file for as long as the file is unchanged, so rotating games
  doesn't repeat it. A private game's index row answers a stranger (or a
  signed-out reader) first, so their 404 reads no record and fetches
  nothing from the bucket (#132).
  Writes that rework a whole record go through the gate too (#132): a
  stopped game's visibility change appends one line, numbered after the
  file's last (`append_record_line`, under the game's `record_lock`), and
  then rewrites the game's row, which summarizes the record. So it is
  admitted as a seated read, the rewrite holds the encode slot, and a game
  changes visibility at most `VISIBILITY_CHANGES_PER_HOUR` (12) times an
  hour (the owner is not limited; setting the value it already has is no
  change). It used to load the whole record (`EventStream.load`) to append
  the line, ungated. Measured (round-6 harness, the account's own paused
  12k-event record, 32 flips at a time, 400 in all): before, all 400 were
  answered, the loop lagged p90 542 ms, a running game's append lagged
  p90 366 ms, and a third party's info read took a median 2.6 s. After,
  20,000 flips: 12 changed the record, the rest were `429` or no change;
  loop lag p90 3.3 ms, append p90 3.2 ms, info read median 14 ms.
  A finished game's socket join is the same chunked, gated encode: its
  frames are the reader's seat's view one event at a time, not the kept
  `/events` body, so the kept body isn't reused there.
  Measured (#128, a 20 MB record, 32 at a time, one address): before,
  any `?since=` on a game in memory was free, 160 reads all answered,
  the event loop lagged p90 9.2 s and a running game's append p90
  1.8 s; and since a finished game stays in the registry until the
  machine stops, its kept entries grew with every distinct `since`
  (30,000 requests in 40 s, 30,000 entries, RSS +63 MB). After: 120
  answered and 40 were `429`, loop lag p90 0.25 s, append p90 0.21 s;
  30,000 huge-`since` requests keep nothing (RSS +8 MB).
  Measured for #130 (a 12k-event public game, its boards as deltas, on
  a laptop): before, one account's 12 sockets rejoining `?since=0` 120
  times were all served, the event loop lagged p90 2.7 s, a running
  game's append p90 1.6 s, and a third party's replay info read took
  about 6 s; one seated account's 1,000 `?since=1` reads of its own game
  were all served, and that info read took 5.5 s. After: the 12 sockets
  get one replay and 119 `4429`s; the seated flood gets 29 reads and 971
  `429`s. At the most the gate lets through — 12 accounts each rejoining
  10 times, or 32 addresses each reading `?since=1` within its own
  count, the encode slot busy throughout — loop lag p90 is 8 ms and
  24 ms, a running game's append p90 7 ms and 52 ms, and the third
  party's info read p90 81 ms and 221 ms. A record from before #76, its
  boards whole, still lags the loop by tens of ms (p90 50–100 ms) while
  one of its reads re-encodes the boards, even alone in a thread; the
  box's finished records were rewritten as deltas by #80's recompact.
- **Client.** `#share/<game_id>` (`App.tsx`) renders `Replay` before the
  `/api/me` check — no login screen, no lobby underneath it — with
  `share={true}` swapping the two fetches to the `/api/share/...` routes
  (`getSharedGameEvents`/`getSharedBoardAt` in `api.ts`). Closing it clears
  the hash; a signed-out viewer lands on Login, a signed-in one on the
  lobby, same as opening the app fresh.
- **From the board** (2026-09-18). The game you are playing is in the
  address bar as `#game/<game_id>` — the one screen that used to live
  only in `sessionStorage`, so its URL was whatever tab you came from and
  there was nothing to copy. Every hash screen of the client is a
  deep link with no server route behind it (`StaticFiles(html=True)`
  serves `web/dist`; a path would 404 on reload), and the board now
  follows the same rule: reload, a new tab or a pasted `#game/` opens the
  board — your seat if you hold one, spectating otherwise (`GameView`
  decides from the stream). The deck the board was opened with rides in
  `sessionStorage` per tab (only deck art needs it); a pasted link does
  without. The header's share glyph copies the `#share/` form — the link
  meant for someone else, live and account-free — and its tooltip says
  when the game is private and the link opens for no one but the players.
  Leave and Pause set `#history`, where Rejoin and Resume are.

## Known limits

- Sharing a **private** game to named strangers (a capability grant, with
  revocation) is a bigger feature than this — not proposed; make the game
  public first if you want to share it.
- No comments, likes, notifications, or signed-out pages besides the
  replay itself (no signed-out lobby, History, etc.).
- "Played with" is computed from your last 100 games on each request;
  fine at this scale, a cached edge list if it ever isn't.
- Search still covers every named account, not only the people you have
  played with; a name is public once picked.
- A person's name is the only search key; two people with the same
  display name are told apart by nothing but their games.
