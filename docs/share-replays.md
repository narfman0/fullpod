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
| `GET /api/people/search?q=` | accounts by display name (substring, case-insensitive; never yourself; `[]` for a blank query) |
| `POST` / `DELETE /api/users/{id}/follow` | `{user_id, following}`; `400` for yourself, `404` for an unknown id; idempotent |
| `GET /api/users/{id}/games?limit=` | `{user: Person, visibility, games: [GameSummary]}` under the listing rule above |
| `POST /api/me/history-visibility` | `{visibility: public\|private}` → `{history_visibility}` |
| `POST /api/games/{id}/hide` | participant: `{hidden}` → `{game_id, hidden}` |

`Person` is `{user_id, name, history_visibility, following}` — no email,
no role.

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
  leak. "Copy link" (History, and someone else's games on the People tab;
  hidden for a private game) copies `<origin>/#share/<game_id>`.
- **Only public.** `may_see`/`history_visible` (`routes/games.py`) already
  let *any signed-in account* read a public game; the change is dropping
  "signed-in" for that one case — `may_see` returns `True` for a public
  game before it even looks at who's asking. A private game 404s a
  signed-out request exactly as it already 404s a stranger's account: the
  id is not theirs to confirm either way. Nothing about what a public game
  reveals changes — hidden information is still whatever that seat's
  recorded board already hid from the other players.
- **Finished games only.** A link is a replay, not a spectator feed:
  polling `/events?since=` on a running game would stream every seat's
  board (their own hand) to anyone with the id, unauthenticated and
  unrate-limited. A running public game is `409` ("still being played");
  a running private one is `404` like any private game — visibility is
  checked first so the id confirms nothing. Watching live stays a
  signed-in spectator's thing (`multiplayer-pods.md`), and "Copy link"
  only shows on rows that are over.
- **Where it lives.** `routes/share.py`: `GET /api/share/games/{id}`
  (+ `/events`, `/board?at=`), thin wrappers around the same
  `_game_info_data` / `_game_events_data` / `_game_board_data` the
  authenticated routes call, now parameterized on `ident: Identity | None`.
  `app.py`'s `PUBLIC_API` exempts the `/api/share/` prefix (and
  `/api/cards/by-name/`, so card images and oracle text still render for a
  signed-out viewer) from the session middleware. No other route changed
  its auth requirement.
- **Client.** `#share/<game_id>` (`App.tsx`) renders `Replay` before the
  `/api/me` check — no login screen, no lobby underneath it — with
  `share={true}` swapping the two fetches to the `/api/share/...` routes
  (`getSharedGameEvents`/`getSharedBoardAt` in `api.ts`). Closing it clears
  the hash; a signed-out viewer lands on Login, a signed-in one on the
  lobby, same as opening the app fresh.

## Known limits

- Sharing a **private** game to named strangers (a capability grant, with
  revocation) is a bigger feature than this — not proposed; make the game
  public first if you want to share it.
- No comments, likes, notifications, or signed-out pages besides the
  replay itself (no signed-out lobby, History, etc.).
- "Played with" is computed from your last 100 games on each request;
  fine at this scale, a cached edge list if it ever isn't.
- A person's name is the only search key; two people with the same
  display name are told apart by nothing but their games.
