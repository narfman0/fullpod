# Share replays: follow people, public histories (2026-09-17)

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

## Known limits

- No unlisted token links for people outside the app (`?share=<token>`):
  decide when there is a host with strangers on it.
- No comments, likes, notifications, or signed-out pages.
- "Played with" is computed from your last 100 games on each request;
  fine at this scale, a cached edge list if it ever isn't.
- A person's name is the only search key; two people with the same
  display name are told apart by nothing but their games.
