# Game privacy: public or private, chosen per game like a lobby

Owner request (2026-09-17): the owner's History and live list show every
game on the box — friends' games, the two CI games after each dev deploy
(`.github/workflows/deploy-dev.yml`, labelled "Smoke") — and anyone with
a table code can watch a game that was meant for four friends. Every game
and table gets a `visibility: public | private`, set when it is created
(the wizard and `POST /api/tables` / `POST /api/games`), changeable by
the host while it runs.

## What private means

- Not in any listing but the participants' own (`GET /api/games` today
  shows the owner everything, a friend only their own games,
  `history.list_games(owner=)`; a public listing does not exist yet — this
  flag is what `share-replays.md` and any "live games" page filter on, so
  it lands first, and share-replays' "per-game override (hide one game)"
  becomes this flag rather than a second one).
- Not spectatable: `POST /api/tables/{code}/watch` and the seat-less
  websocket refuse unless the caller sits, created it, or is the owner
  (`routes/games.py` `may_touch`, `history_visible`). The code still
  seats invited players — a private table is still a table with a QR —
  it just stops admitting watchers after the seats are full.
- The replay and `GET /api/games/{id}` follow the same rule; the ledger,
  reports and the owner's health views are unaffected (the owner sees
  everything, as today, but the owner's History gets a "mine only" filter
  so the box-wide view is a choice, not the default).

Public = today's behaviour, and the future listing/spectate surface.
Default: private for tables (a code is an invitation, not an
announcement), public for solo games against AI (nothing to hide, and
replays are the thing worth sharing). Record it on `game.created`
(`data.visibility`) so replays and the record know, and on the table JSON.

## Game notation follows the game

FPN (`game-notation-fpn.md`, `docs/replay-notation.md`) is rendered from
the record, so it is one more read of the game and obeys the same rule:
the render endpoint and "Copy game" on History and at the top of a
report answer only whoever may see the game (participants, creator,
owner for a private game; anyone the listing admits for a public one).
Notation carries only what the action made public — a private game's
hidden hands stay hidden in its FPN as in its replay — so what a
participant copies is theirs to paste elsewhere, like a screenshot; the
flag governs the server's answer, not the text once handed out. Later,
"paste a game and watch it" creates a new record on the importer's
account with the importer's visibility choice (default private), never
inheriting the source game's; the pasted text identifies no source game
id, so a public replay of it links back only if the importer says so.

## CI games are private, from a test account

The post-deploy smoke and pod run as **the owner's** token
(`FULLPOD_SMOKE_TOKEN`), which is why "Smoke" games sit in the owner's
History and count as the owner's. Make a `ci@` friend account on dev
(allowlisted, `role: friend`, no LLM budget — CPU seats only, as the
smoke already is), mint its personal access token
(`docs/soft-launch-auth.md`), and move `FULLPOD_SMOKE_TOKEN` to it;
`FULLPOD_SMOKE_GUEST_TOKEN` likewise becomes a second CI account. The
smoke client passes `visibility: private`, and `client.py smoke|pod` gain
`--private`. Then the owner's list shows the owner's games, CI's show
only to CI, and a test that asserts a private game is invisible to a
third account and unwatchable by code runs in `make check`.

Done when: the wizard and table page offer the choice, the API refuses a
private game to a stranger (listing, GET, events, ws, watch, FPN), CI games on
dev belong to the test account and are private, `docs/api.md` and
`docs/multiplayer-pods.md` record the rule, and this file is gone.
