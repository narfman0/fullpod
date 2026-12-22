# API — HTTP endpoints, the game websocket, and one transcript

What a client (the browser, `fullpod_server/client.py`, a test) can say to
the server. The browser and the headless client speak exactly this; there
is no separate scripting API (decision 2026-09-15: the websocket already
carries everything the client can do).

Conventions: JSON in and out; every `/api/*` route except `/api/auth/*`,
`/api/status` and `/healthz` needs the session cookie (`fp_session`,
HttpOnly) or a personal access token (`Authorization: Bearer fp_…`,
`soft-launch-auth.md`) and answers `401` without one. Errors are `{"detail": "…"}` with
the status. Assertion-style validation errors are `400`; "you can't see
that" is a `404` (no enumeration); a rule ("table is full") is `409`;
LLM features off / engine down is `503`; budgets `402`; owner-only `403`.

Every HTTP request body, signed in or not, is capped at 512 KB
(`body_limit.py`): over it the answer is `413` and no route runs — refused
from `Content-Length`, or, for a chunked body, as soon as the bytes pass
the cap. The largest body the client really sends, a builder save of a full
deck with a 100-card considering list, every line with its printing and
tags, and a full gameplan, is about 105 KB; with both lists at their
250-line cap it is still about 230 KB.
The fields a request stores have caps of their own (`models.py`, `422`
past them): a pasted list 50,000 characters, a mainboard or considering
list 250 lines, ten tags a line of 40 characters each, a card name 200
characters, an image URL 1,000, 200 playmats by commander, a token-art
signature 200 characters.

## Sign-in and account

| route | body → response |
|---|---|
| `POST /api/auth/request` | `{email}` (≤ 254 chars) → `{ok, sent?: "paste"\|"resend", limited?}`; any address gets a link (20 per IP — an IPv6 /64 — per hour, 3 per address per 15 min, at most `FULLPOD_MAIL_DAILY_CAP` emails a day, notices included); the link is `FULLPOD_PUBLIC_URL` + `/auth/verify?token=…`, or the path alone on a couriering box without one, never the request's host; the account is created when it is clicked |
| `GET /auth/verify?token=` | the magic link: a page whose one button POSTs back; expired/used → `302 /#login?error=expired` |
| `POST /auth/verify?token=` | same-site only (`Sec-Fetch-Site`/`Origin`, else 403): burns the token, sets the cookie, `303 /` (`soft-launch-auth.md` "Sign-in under attack") |
| `POST /api/auth/logout` | clears the cookie |
| `GET/POST /api/auth/tokens`, `DELETE /api/auth/tokens/{id}` | personal access tokens: `{label}` → `{token, id, label, …}` shown once; list; revoke (deletes it). An account holds at most `MAX_TOKENS_PER_ACCOUNT` (20): `409` past it |
| `GET /api/me` | `{user_id, name, role: owner\|friend\|tester, email, plan: owner\|pro\|supporter\|free, llm_allowed, ads, patreon: null\|{name, status, cents, plan, linked, checked}, budget: null\|{daily_usd, monthly_usd, today_usd, month_usd}, credits: null\|{balance_usd, reserved_usd, month_charged_usd, estimates_usd}, has_password, history_visibility, report_emails, token_art, mats}` |
| `GET /api/plans` | public — `{plans: [{id, name, blurb, perks, ads, monthly_credit_usd, price_usd}], estimates_usd, patreon: {enabled, url}}` (`plans.md`) |
| `POST /api/patreon/link` | `{url}` — Patreon's consent page for linking this account; 503 when Patreon is not set up (`patreon.md`) |
| `GET /auth/patreon/callback` | where Patreon sends the browser back; redirects to `/#account?patreon=linked\|taken\|error` |
| `POST /api/patreon/unlink` | `{ok}` — forget the link and the plan its pledge was worth |
| `POST /api/patreon/webhook` | public, signed (`X-Patreon-Signature`) — Patreon's `members:*` events; 401 on a bad signature |
| `GET /api/me/credits` | `{credits, entries: [{ts, user_id, delta_usd, reason, ref, by}]}` — your balance and your own credits ledger, newest first (`credits.md`) |
| `POST /api/me` | `{name}` → `{name}` |
| `POST /api/me/password` | `{password, current?}` → `{ok, has_password}`: set, change or clear (`""`) your password (`soft-launch-auth.md`); `current` required when one exists (`403` wrong), `400` under 8 characters, `429` past 10 calls in 15 minutes |
| `POST /api/me/history-visibility` | `{visibility: public\|private}` → `{history_visibility}` — whether your history is listed to others (`share-replays.md`) |
| `POST /api/me/report-emails` | `{enabled}` → `{report_emails}` — whether closing one of your problem reports emails you what was done (`app-health.md` "Reporter loop"); on by default |
| `POST /api/me/mats` | `{default?: {style, art}, by_commander?: {name: {style, art}}, share?}` → `{mats}` — your playmats, the whole record (`board-ui.md` "Playmats") |

On the box that runs the server, `client.local_owner_cookie()` mints the
owner's cookie from `$FULLPOD_HOME/secret` — no flag needed.

## Status

| route | response |
|---|---|
| `GET /api/status` | `{features: {llm, maintenance}, engine: ready\|warming\|down\|off, games_running, max_games, version: {sha, engine_pin, data}}` |
| `GET /healthz` | same body; `503` only when the engine is `down` (see `app-health.md`) |
| `GET /api/changelog` | public, no auth needed: `{entries: [{date, sha, summary, fixes, changes}]}`, newest first, last 10 (`changelog.md`) |
| `GET /api/usage` | owner only (`403` otherwise; an account's own balance is `/api/me/credits`): the usage ledger summary (`cost-and-usage.md`), with `credit_liability_usd` — the balances we owe (`credits.md`) |

## Cards and decks

| route | notes |
|---|---|
| `GET /api/cards/search?q=&limit=` | `{cards: [Card]}` |
| `GET /api/cards/by-name/{name}` | one Card |
| `GET /api/cards/{oracle_id}/printings` | `{printings}` (Scryfall, cached) |
| `GET /api/decks` · `GET /api/decks/{id}` · `POST /api/decks` · `DELETE /api/decks/{id}` | your decks; `POST` takes `{paste, name}` to import (a `paste` that is just a Moxfield deck link is refused 400 — nothing fetches it; export the list and paste that), `{precon_id, name?}` or `{ai_deck_id, name?}` to clone a bundled precon or a generated deck (a golden deck's reviewed plan comes with the copy), or `{deck_id?, name, commanders, mainboard, considering?}`; every shape may carry `gameplan` (absent keeps the stored one, `""` clears; 422 over `MAX_PLAN_CHARS`). Responses carry `validation`, `gameplan`, `gameplan_hash` (the list the plan was written for) and `list_hash` (the list as it stands) — `decks.md` "Gameplan". A new deck past `MAX_DECKS_PER_ACCOUNT` (500) of an account's is `409` (the owner is not capped) |
| `POST /api/decks/{id}/gameplan` | write the model's gameplan for this deck onto it: the same call and cache an AI seat uses, so a list that already has a plan costs nothing (`cached: true`) and a new one is one `gameplan`-tier call charged to you → the deck plus `cached`. Replaces the plan the deck carried. `422` with no commander, `403` for a free plan, `402` past a budget, `503` without a provider key |
| `POST /api/decks/parse` | `{text}` → `{mainboard, commanders, unknown}` without saving |
| `GET /api/decks/{id}/strengthen` · `POST /api/decks/{id}/strengthen {bracket?, goal?}` | "make this deck stronger" (`deck-strengthen.md`): the newest report about your deck as it now stands (`GET`, `404` with none — never generates), or one Opus call charged to you → `{assessment, target_bracket, swaps: [{out, in, why}], keep, warnings, model, usd, cached}`. Advice only: every `in` is validated (legal, in identity, not already in the deck, engine-implemented, at or under the bracket) and the deck is never edited. `403` for a free plan, `402` past a budget, `409` while a pass for that deck runs |
| `POST /api/decks/{id}/moxfield` | set the Moxfield deck this list is maintained on (`{url}`, a link or bare id; empty unlinks), so the deck's page can link out to it. Stores a string and fetches nothing — there is no sync (`decks.md` "The Moxfield link") |
| `GET /api/precons` · `GET /api/precons/{id}` | bundled decks `[{precon_id, name, …}]`; one of them in the deck shape (mainboard, commanders, `validation`, `strategy`) for the read-only view |
| `GET /api/ai-decks` · `GET /api/ai-decks/{id}` | opponent decks: the curated golden decks from the repo (`golden: true`) first, then the ones generated before generation left the product (`golden-decks.md`). Read-only: nothing drafts one over HTTP — that is the authoring CLI — and nothing deletes one, because the registry is the repo and an opponent deck is served to everybody |

## Games

| route | body → response |
|---|---|
| `POST /api/games` | `{seat?: {deck_id}\|{precon_id}\|{ai_deck_id}\|{}, opponents: [{deck_id}\|{precon_id}\|{ai_deck_id}\|{bracket: 1-5}\|{}, cpu?: bool] (1–3), player_name?, visibility?: public\|private}` → `{game_id, ai_decks: [name]}`. An opponent's `deck_id` is one of *your* decks (`ai-opponents.md` "Your own deck as the opponent's"): the seat's own checks (404 not yours, 422 no commander / unknown name / unsupported card), and the plan the deck carries. `{}` = a random precon; `{bracket}` serves a golden deck of that bracket (409 when the registry has none — nothing is generated on the spot). `cpu` defaults true (XMage's own AI, free); `cpu: false` seats an LLM pilot (`402` short of credit for its seats — and for a new gameplan, an LLM seat on your own deck with none written or cached; `429` past your hourly gameplans; `credits.md` "Who pays"). `visibility` defaults to `public` for a solo game (`multiplayer-pods.md` "Visibility"). Waits for the engine to warm (up to 150 s) before answering. |
| `GET /api/games?limit=&all=&cursor=&q=&result=&format=&since=&until=&person=` | your games — created or sat at — as history rows (`GameSummary`: seats, turns, finished/aborted/live, result, winner, usd, duration, visibility), newest first, one page at a time: `{games, next}` where `next` is the cursor of the page after this one (pass it back as `cursor=`; `null` on the last page; `limit` ≤ 100). `all=1`, owner only, lists every game on the box; anyone else's `all=` is ignored. Filters compose onto either listing: `q` a case-insensitive substring of a deck name, seat label, the format, the result or the game id; `result` one of `won\|lost\|done\|aborted\|paused\|live` (won/lost judged from your own seat — a game you weren't at matches neither); `format` exact; `since`/`until` a `YYYY-MM-DD` UTC day (`until` inclusive) or epoch seconds, against `started`; `person` a user id who sat at the game. A bad cursor, result or date is `400`. The rows are the `games` index's (`production.md` step 4) and the order is when each row was last written (created, a seat joined, parked, resumed, finished), so a game written between two pages moves above the cursor and is missed until the next fresh load; the walk stops once the page is full and one more match is known |
| `GET /api/games/{id}` | `{game_id, live, status: running\|finished\|aborted\|interrupted, format, seats: [{seat, label, deck, human}], human_seats, my_seat, visibility, can_host, turn, last_seq, waiting_on, result, winner}` — live from memory, else from disk. A private game you are not at is `404` (here, on `/events`, `/board`, the socket) |
| `POST /api/games/{id}/visibility` | host (seat "You", the creator, or the owner): `{visibility: public\|private}` → `{game_id, visibility}`; live or from History; a playing table follows; `403` for anyone else who can see the game. A stopped game's change is a costly read (`429` one at a time, or past 12 changes of that game an hour; `share-replays.md` "What a read costs") |
| `POST /api/games/{id}/cpu-speed` | host (as for visibility): `{cpu_speed: quick\|normal\|patient}` → `{game_id, cpu_speed, seats}` — every XMage-AI seat thinks at most 2 / 4 / 8 s from its next think (`seats`: how many the engine was told), recorded as `rules.changed`; a live game only (`409` otherwise), `403` for anyone else who can see it |
| `GET /api/games/{id}/events?since=&boards=` | `{events: [Event]}` from `seq >= since` (default everything); live from memory, else from disk. Boards are `board_delta`s to fold per seat in order — a record from before #76 is re-encoded on the read, its first board per seat whole — which is what the replay downloads and folds (`replay-notation.md` "Boards are changesets"). `boards=0` leaves them out — each `board.state` carries `board_ref` instead |
| `GET /api/games/{id}/board?at=<seq>` | `{seq, seat, board}`: the whole board of the `board.state` at that seq, folded from the stream (cached in memory per game) |
| `POST /api/games/{id}/concede` | seated player: give up — the engine records the loss; the game ends (solo) or goes on for the rest of the table → `{game_id, seat}`; `403` for a watcher, `409` when nothing is running to concede to (`game-runtime.md` "Leaving and conceding") |
| `DELETE /api/games/{id}` | abort: ends the game for everyone with no result (kills the pilots and the engine's game). The headless client's `--leave`; the browser's Leave doesn't call it — leaving keeps the seat for a Rejoin |
| `POST /api/games/{id}/skip` | host or owner: `{seat}` → that human seat's pending decisions asked at least `FULLPOD_IDLE_SEAT_S` ago answered with the safe default (Deny for undo consent); `{skipped: [request ids]}`; 409 when the seat has decisions pending but none that old |
| `POST /api/games/{id}/resume?opponent=llm` | the game's own people — the owner, its creator, anyone seated at it: continue a paused game (`save-resume.md`) → `{game_id, replaying, from_snapshot}`; `404` for anyone else, public game or not; `409` with the resume model's reason, or when it is already running (rejoin it). `opponent=llm` hands each XMage-AI seat to an LLM pilot at a saved-board resume, the creator only (`403` otherwise). A resume that seats any LLM pilot gates the creator's account as a new game does (`403` without LLM access, `402` short of credit per LLM seat and per new gameplan, `429` past the creator's hourly gameplans; `credits.md` "Who pays"). An account resumes at most 20 games an hour (`429`; the owner is not limited); a second resume of the same game while one is starting waits for it and gets the rejoin `409` |
| `DELETE /api/games/{id}/history` | host (the creator) or owner: delete a finished or parked game everywhere (bucket, disk, index row) → `{deleted}`; `404` for anyone else, a table's guest included (they hide it instead); `409` while it runs or an open problem report points at it |
| `POST /api/games/{id}/hide` | participant: `{hidden}` → `{game_id, hidden}` — leave one game out of your public history (`share-replays.md`) |

## Game review (`game-review.md`)

| route | |
|---|---|
| `GET /api/games/{id}/review?seat=` | the cached after-action report for a seat (default: yours), or `404` — never generates |
| `GET /api/me/reviews` | `{reviews: [{review: Review, game: GameSummary \| null}]}` — every review you paid for, newest first; `game` is `null` once its logs are deleted, the review stays |
| `POST /api/games/{id}/review` | `{seat?, force?}` → `Review` (summary, turns with `seq`, patterns, deck_notes; model, usd, cached): the cached one, or one Sonnet call charged to you. `409` while the game runs, `403` for anyone who didn't sit at it or a free plan, `402` past a budget, `400` for a non-human seat; `force` is the owner's |

## Spectate (`spectate.md`)

| route | |
|---|---|
| `GET /api/spectate?limit=` | `{live: [GameSummary], recent: [GameSummary]}` — public games running now, and public games that finished with a result and a turn played, newest first; a game a participant hid stays out of `recent`. No spend on the rows. One walk of the index answers every viewer for 10 s, or until the index changes |

Until a game is **finished** — running, paused, parked or crashed alike — `/events`, `/board?at=`, their `/api/share/` twins and the socket apply the same per-seat rule (`games.redact`): another human seat's boards lose `hand` and `is_you` — a delta every hand change, and its digest — and `looked_at`, their `decision.requested` is a `decision.waiting {seat, kind, request_id}`, their `decision.taken` is `{request_id, hidden: true}`, their `loop` and `private` `engine.message`s and loop events are not sent at all, and their "Repeat ×N" lines keep only the count (`{text, repeat: {times}}`, `{text, repeat_ended, done, times}`, with no loop label in the text); an AI seat's `decision.taken` is hidden the same way and its `ai.thought` and `ai.gameplan` are not sent to anyone; your own seat's pass whole. `game.created` and `game.resumed` lose `seed` and `deck_hashes` for every seat and carry `seeded` instead. A finished record (one with `game.finished`) is read whole, and so is any record for the owner when they have no seat in the game (`spectate.md`). A finished game's first `/events` load (`since=0`) is the same for every reader and is kept in memory until its record changes (`replay_cache.py`); `since` past the end reads as the end. Every read that costs a whole record goes through one gate (`read_gate.py`, #130): an events read from disk, one of a game in memory longer than `LIVE_TAIL_EVENTS` (200) events, a board read whose fold isn't cached (a record on disk, or a live game the cached fold is more than 200 events behind), and a socket join with a backlog (or a `board.sync` fold) that long. It is charged to every reader but the owner — the `/api/share/` routes to the address, `SHARE_READS_PER_HOUR` (120); the signed-in routes and the socket to the account, `SEATED_READS_PER_HOUR` (300) at a game it sits at and `STRANGER_READS_PER_HOUR` (120) at one it doesn't — and a reader holds one such read at a time: a second while the first is in flight or waiting is refused rather than queued. Either refusal is `429` (the socket's `4429`). A kept body, a live game's short `?since=` tail, a board from a cached fold, a socket reconnect's tail and the info read (`GET /api/games/{id}`, from a kept summary) cost none (`share-replays.md` "What a read costs").

## People (`share-replays.md`)

| route | |
|---|---|
| `GET /api/people` | `{following: [Person], played_with: [Person]}`; `Person` = `{user_id, name, history_visibility, following}` |
| `GET /api/people/search?q=` | accounts by display name, at most 20; never one still named after its email (`share-replays.md`). The names are read once per 30 s, or when one changes, and shared by every search (`production.md` "What one request may cost") |
| `POST` / `DELETE /api/users/{id}/follow` | `{user_id, following}`; idempotent; `400` for yourself; `409` for a new follow past 500 (the owner is not capped) |
| `GET /api/users/{id}/games?limit=` | `{user, visibility, games}` — that person's history as you may see it |
| `POST /api/reports` | `{game_id?, seat?, note, expected?, category?, cards?, event_seq?, request_id?, kind?, context?, console?}` → `{id, game_id, events}`; the server attaches the events window ending at `event_seq`, the pending decisions and the game's provenance; no `game_id` = an idea (`app-health.md`). A game is reported only by someone who sat at it or created it, or the owner — `404` for anyone else, a public game included, and a `game_id` that is not a game id. `429` past 10 reports an hour or 20 open ones on one account; the owner's are not limited |
| `GET /api/reports/mine` | your reports, newest first, with `state`, `latest_note` |
| `GET /api/reports/{id}` | one report with `latest_note`: any, whole, for the owner; your own with the capture emptied — `events: []`, `pending: []`, `provenance: {}`, no `perf` (it reads past your seat: every hand, the seed, every decklist) |
| `POST /api/reports/{id}/verify` | `{worked, note?}` — the reporter closes it, or sends it back to `new` with the note; 409 on a `new` report or one already there; never mails the reporter (`app-health.md` "Reporter loop") |
| `GET /api/reports?state=new&limit=` | owner: the work queue, oldest first, each with its full capture and `latest_note` (the last of `notes`, as on the reporter's list; a `Triaged …` marker is read there — `app-health.md` "Being told") |
| `PATCH /api/reports/{id}` | owner: `{state?: new\|in_progress\|closed, labels?, external_ref?}`; an unknown state is `409` |
| `POST /api/reports/{id}/notes` | owner: `{text}` appended to the notes log |

## Tables (pods)

All take/return the public table view: `{table_id, code, status: open\|
starting\|playing\|done, visibility: public\|private, size, seats: [{seat,
kind: human\|ai\|cpu, name, ready, is_host, you, deck_label, deck?}],
game_id, you_are_host, can_start: null\|reason}`.

| route | body |
|---|---|
| `GET /api/tables` | `{tables: [...], joinable: [{code, host_name, seats: [name], size, invited}]}` — the ones you sit at, and the open ones you may join without the code: the host invited you, follows you, or has played with you (invitations first) |
| `POST /api/tables` | `{name?, seats?: 2-4, visibility?: public\|private}` — host; private by default (the game it starts is private too). `409` with three of yours open, `429` past 20 an hour (the owner is not capped; `multiplayer-pods.md` "What one account may open and ask") |
| `GET /api/tables/{code}` · `GET /api/tables/{code}/qr.svg` | |
| `POST /api/tables/{code}/join` | `{name?}` |
| `POST /api/tables/{code}/leave` | |
| `POST /api/tables/{code}/seat` | `{deck: {kind: random\|precon\|deck, precon_id?, deck_id?}, name?}` |
| `POST /api/tables/{code}/ready` | `{ready: bool}` |
| `POST /api/tables/{code}/ai` | `{cpu: bool, deck?: {kind, deck_id?, precon_id?, ai_deck_id?, bracket?, label?}}` — host only; `kind: deck` is one of the host's own decks (404 not theirs, 422 no commander at the pick; the rest of the checks at start) |
| `DELETE /api/tables/{code}/seats/{seat}` · `POST /api/tables/{code}/size {size}` | host only |
| `POST /api/tables/{code}/visibility` | host: `{visibility: public\|private}`, before or during the game (a playing game follows); `403` for anyone else |
| `POST /api/tables/{code}/start` | → the view plus `game_id`; `409` with the reason from `can_start`; LLM seats gate the host as `POST /api/games` does, asked again at start (`403` without LLM access now, `402`, `429`) |
| `POST /api/tables/{code}/watch` | after the start: on a public table anyone signed in with the code watches read-only → `{game_id}`; on a private one `403` unless you sit at it (the owner may always watch) |
| `POST /api/tables/{code}/invite` | host: `{email}` → sent a sign-in link that lands on this table |
| `POST` / `DELETE /api/tables/{code}/invite/{user_id}` | host: invite an account (or withdraw it) → the view, whose `invited: [{user_id, name}]` is the host's alone (`[]` for anyone else); `403` not the host or someone the host neither follows nor has played with, `404` unknown person, `400` yourself, `409` past 12 asked, `429` past 30 invitations an hour. No mail |

`WS /ws/tables/{code}` pushes `{type: "table", table}` on every change and
closes once the table is `playing` or `done`; `4429` (after accept) when the
account already holds `MAX_SOCKETS_PER_ACCOUNT` (12) table sockets — the
join page polls instead, as on any close (#126). The server reads the
socket only to see it close (#128): a closed tab frees its slot at once.

## Owner admin

`/api/admin/flags` (GET, `POST /{key} {enabled}` for a boolean flag, `{value}` for a choice), `POST /api/admin/users/{id}/plan
{plan}`, `POST /api/admin/users/{id}/role {role}` (friend or tester —
`soft-launch-auth.md`), `/api/admin/users`, `/api/admin/pending-links`,
the credits family — `GET /api/admin/credits`
(every account's balance), `GET /api/admin/credits/{id}` (one account
with its ledger) and `POST /api/admin/credits/{id} {usd, reason, note}`
(grant, or take back with a negative amount; `credits.md`) — and the health family — `/api/admin/health`,
`/api/admin/metrics?days=`, `/api/admin/alerts`, `/api/admin/reports`,
`/api/admin/reports/{id}` (`app-health.md`; the two-segment
`/{game_id}/{id}` form serves reports filed before 2026-09-16), and
`GET /api/admin/engine-log?lines=` → `{path, exists, size, mtime, lines,
cut}`: the last `lines` (default 200, at most 2000, from at most the
last 512 KiB) of `$FULLPOD_HOME/engine/seat-host.log`; `cut` = there is
more above; a box with no log yet answers `exists: false`, not 404
(`client.py engine-log`, `app-health.md` "Reading the engine log").

## The game websocket: `WS /ws/games/{game_id}?since=<seq>&sync=<0|1>`

Accepted, then closed with `4004` unknown game, `4401` not signed in,
`4403` not your game, or `4429` when the account already holds
`MAX_SOCKETS_PER_ACCOUNT` (12) game sockets across every game, has joined
`SOCKET_JOINS_PER_MINUTE` (30) in the last minute (#132; the owner is not
limited), or when a join that costs a whole record (a backlog from `since` longer than
`LIVE_TAIL_EVENTS`, a page load's `since=0` in a long game, or a long
`board.sync` fold) is refused at the read gate (above: the account's
hourly count, or its one costly read already running). An admitted long
backlog is redacted and encoded off the event loop, a chunk at a time. A client
message over `WS_MAX_BYTES` (64 KiB; the largest real one is a few KB)
closes the socket with `1009`; uvicorn is started with the same
`--ws-max-size` and `--ws-max-queue 4`, so on the box it is refused before
it is buffered (`routes/game_socket.py`, #122).

**Server → client**, one JSON object per message:

- `{"type": "seat", "seat": "You" | "P2" | null, "human_seats": [...], "idle_seat_s": 300, "last_seq": 41}` —
  first message; your seat (`null` = spectator). Key everything off it.
  `last_seq` is where the record stood as you connected (`-1` for an empty
  stream): everything up to it was already said before you arrived, which is
  how the chat's unread count knows what is new.
- `{"type": "board.sync", "seq": 40, "seat": "You", "board": [...]}` — only
  with `since` > 0 and not `sync=0` (a client that has the stream so far
  has its bases; the board's reconnect sends it), before the events: each seat's last board from before
  `since`, whole, folded in memory and redacted like its events; the base
  the `board_delta`s after it fold onto. Not an event of the stream.
- `{"type": "event", "event": Event}` — every event from `since` on, then
  live. `Event = {seq, ts, type, data, seat?}`. A `board.state` carries
  `board_delta` (`replay-notation.md` "Boards are changesets"). Another
  human seat's `board.state` arrives with hands stripped (and no digest
  or `looked_at`); their `decision.requested` arrives as
  `decision.waiting {seat, kind, request_id}`; their `private`
  `engine.message`s ("You look at: …") never arrive.
- `{"type": "stops", "full_control": bool, "applied": bool}` — reply to
  a stops message.
- `{"type": "error", "kind", "message"}` — a rejected client message
  (decision already answered / not yours / not one the question takes,
  undo with nothing pending, a chat
  message from a spectator or at a table with chat off, unknown type).
  `kind` is the message it refuses (`"chat"`, `"undo"`, …), so the client
  shows the refusal where that message was written — a refused chat line
  goes back to the composer, the rest to the decision panel.
- `{"type": "pong"}`.

**Client → server**:

- `{"type": "decision", "request_id", "choice"}` — answer a
  `decision.requested` addressed to your seat with one of its option ids,
  or an answer composed from them (`atk:`, `blk:`, `amt:`, `amts:`,
  `pay:`, `auto:`, `always:`; `game-runtime.md` "Decisions in play").
  Anything else is refused with an `error` and the request stays pending.
- `{"type": "undo", "turns": 0-3}` — answer the pending decision with the
  rollback marker (to the start of this turn / N turns back).
- `{"type": "pass_until", "until": "my_turn" | "prev_end_step" | "stack_resolves"}`
  — pass the pending priority window and keep passing until that window
  (`board-ui.md` "Hold Pass"); the same marker mechanism as undo.
  `{"until": null}` is the opposite: drop the hold ("Stop holding"),
  answering nothing — it needs no pending decision, and the question the
  seat is sitting on stays theirs.
- `{"type": "repeat", "times": 1-100}` — the loop banner's "Repeat ×N"
  (`game-runtime.md` "Decisions in play"): answer the pending decision with
  the repeat marker, and the driver gives the answers of the round the seat
  has been going by hand that many more times, from that question on. Offered
  after a `loop.repeatable`; with no round on record, or a pending question
  that is not the round's next, nothing is armed and the stream says so.
  `{"times": 0}` stops a running repeat, answering nothing.
- `{"type": "take_back"}` — untap the mana tapped at the pending priority
  window (`game-runtime.md` "Undo"; offered when the request carries
  `can_take_back`); the same marker mechanism, the window is asked again.
- `{"type": "stops", "full_control": bool}` — ask at every priority
  window (true) or only at the smart stops.
- `{"type": "forget_answers"}` — drop every "always answer this the same
  way" this seat gave the engine (`board-ui.md` "Remembered answers").
  Answers nothing and needs no pending decision; the stream says so.
- `{"type": "chat", "text"}` — say something to the table
  (`game-runtime.md` "Player chat"): appended as a `chat.message` event.
  Seated humans only, while the table's `chat` rule is on and the game is
  not over; trimmed, 1–500 characters, at most 5 per seat per 10 s.
- `{"type": "ping"}`.

Reconnect with `?since=<last seq + 1>` (and `sync=0` when you kept the
events): the subscription is registered under the append lock, so nothing
falls between the backlog and live. A reconnect's short tail is free at
the read gate.

### Event types (the stream is the product; `events.py`)

| type | data | seat |
|---|---|---|
| `game.created` | `players`, `format`, `seat_labels`, `display`, `seat_users` (seat id → engine username; `game.resumed` carries its own, `board-ui.md` "Seats are ids"), `owner`, `visibility`, `seat_people`, `human_seats`, `mode`; `seed` and `deck_hashes` on the record, `seeded` instead of both on a read of an unfinished game (above) | |
| `game.visibility` | `visibility: public\|private`, `by` — the host changed who may watch; the last one wins over `game.created` (a record with neither is private) | |
| `rules.changed` | `cpu_speed: quick\|normal\|patient`, `by` — the host changed the table's CPU speed mid-game (`ai-opponents.md` "CPU speed"); laid over `game.created.rules`, the last one wins, and a resume re-applies it | |
| `seat.joined` | `deck`, `strategy`, `ai_deck_id?`, `deck_id?` (provenance when a seat plays one of the player's own decks — the record carries the list as played, not a live pointer), `precon_id?` (the bundled precon the seat played), `random?` (`true` when the server dealt the deck at random rather than by name, so a rematch deals at random again), `cpu?`, `mat?: {style, art}` (the seat's playmat as resolved for this game, `docs/board-ui.md` "Playmats"; absent = kept private) | the seat |
| `ai.gameplan` | `deck`, `hash`, `cached`, `plan` — read only once the game is finished (or by the owner from outside it): the deck may be a player's own (#126) | AI seat |
| `engine.message` | `text` (`— Turn N (who) —` marks turns — every one names the active player, turn 1's being held until the starting player is chosen; `setup_seconds` on "Table ready in Ns"; `hold_ended` on "Stopped holding", `board-ui.md` "Hold Pass"; `loop` on the loop detector's banner, which only that seat's log shows; `private` on a line only its seat is ever sent — "You look at: … (source)", one per look, `board-ui.md` "Revealed and looked-at cards"; `repeat: {times, steps}` on "Repeating the … loop ×N" and `repeat_ended`, `done`, `times` on the line that says how a repeat ended, `game-runtime.md` "Decisions in play"), `game_seq?` | sometimes |
| `board.state` | `board_delta` against the seat's previous board (`replay-notation.md` "Boards are changesets"; a full `board` — a record from before #76, a reset — replaces), folding to `board: [{name, seat, life, hand_size, library_size, is_you, is_active, hand?, battlefield?, graveyard?, commanders?, …}]` (`name` is the label, `seat` the seat id the client keys on — `board-ui.md` "Seats are ids"); `game_seq`, `moves?`, `revealed?`, `looked_at?` (`[{name, cards}]`, this seat's looks, oldest first, on every board until the seat's next answer — `board-ui.md` "Revealed and looked-at cards"), `combat?` — the current combat's groups while there is one, `[{attackers: [{id, name, power, toughness}], blockers?, blocked, defending?, defender?}]`: `defending` is the seat id attacked (a player, or the controller of the planeswalker or battle attacked; `seat_loop.seated_combat`), `defender` the planeswalker's or battle's name when that is what is attacked (`board-ui.md` "Attackers name their defender"); a board whose only change is its combat is still appended | the human seat it is for |
| `decision.requested` | `request_id`, `message`, `options: [{id, label, detail?, produces?, ref?: {card?, player?, seat?, kind, zone?, defenders?, can_block?, block_reason?}}]` (`seat` beside a player target's `player` label) (`produces` on a mana source is what tapping it adds with the board's replacements applied, `{G}{G}` where the text reads `{G}` — `board-ui.md` "Paying with several sources"), `kind: priority\|attackers\|blockers\|target\|mana\|confirm\|amount\|pile\|choice`, `multi?`, `context?`, `required?`, `can_cancel?`, `combat_phase?`, `note?` (the engine's word on this question: on a `target`, why the pick just made was refused and the question is asked again — "Ground Seal: Cards in graveyards can't be the targets of spells or abilities." — only on the question directly after the refusal, `board-ui.md` "A refused target says why"; on a `mana` prompt, advice on paying with a special action), `incoming_attackers?` (`{id, name, min_blockers?}`; a blocker's `ref.can_block` lists the ones it may block, `board-ui.md` "Blocking"), `already_attacking?`, `stack?`, `holding?` (a "Pass until…" hold still armed behind this question, `board-ui.md` "Hold Pass"), `search_zone?` (a card search's zone — `hidden` is a library search, `board-ui.md` "The rest of your deck, dimmed"; a spell being targeted is `stack`; a card target's own zone rides on its `ref.zone`) | the seat asked |
| `decision.taken` | `request_id`, `choice`, `label` — no `request_id` for a pass the driver made under a "Pass until…" hold (label `Pass — holding for …`, `board-ui.md` "Hold Pass"), nor for an answer a "Repeat ×N" gave (same `choice` and `label` as by hand) | the seat (AI seats use `engine-<seq>` ids) |
| `loop.detected` | `key_label` (the card the seat keeps picking), `repeats` — the loop detector fired: the same normalised action four times in one turn with no other seat answering between (the first such action of the seat's turn), or a round the seat is offered that its banner does not name yet, with how often the round's activation has been taken — two, for a round read at its second pass (`game-runtime.md` "Decisions in play"). The banner beside it is the `engine.message` carrying `loop: true`, and both are dropped from every other seat's reads (`games.redact`) | the seat looping |
| `loop.repeatable` | `steps` (the labels of the round's answers, in the order the next round starts) — the seat has gone round the same way twice, and a `repeat` message would give those answers again (`game-runtime.md` "Decisions in play"). Once a round a turn; dropped from every other seat's reads like `loop.detected` | the seat looping |
| `chat.message` | `text`, `name` (the seat's label when it spoke) — a person talking to the table (`game-runtime.md` "Player chat"); readable by everyone who may read the game, writable only by a seated human | the sender's seat |
| `error` | `message`, `stuck?` | sometimes |
| `game.finished` | `result`, `winner?`, `life_totals?`, `aborted?`, `source?` | |

Option ids: `yes`/`no` (confirm — the labels are the engine's own when it
set them, e.g. "Food" / "Treasure"; `no` also means pass / decline / no
attacks / no blocks / keep the hand), `idx:N` (a choice from the engine's
list; ref kind `mana` = tap that permanent for floating mana before
casting), `atk:all` / `atk:p1,p2` — at a pod `atk:p1>P2,p3>P3` /
`atk:all>P2`, each attacker with its defender from the request's
`defenders` (`board-ui.md` "Attacking at a pod") — `blk:…`, `amt:N`,
`always:yes` / `always:no:text` (answer and let the engine answer every
repeat of this question, for the asking ability or for the question
itself; offered where the request carries `auto_answer_text` —
`board-ui.md` "Remembered answers"), `auto:N` (a trigger-order prompt:
that trigger first, the rest of the run in the engine's order with no
further question — `board-ui.md` "Trigger order: Auto-order"),
`__undo__:N`.

## Transcript: host a table, seat a CPU, play to turn 3

What `python -m fullpod_server.client smoke --table` does
(`client.smoke(table=True)`), as wire traffic. `$C` is the session cookie.

```
POST /api/tables            Cookie: fp_session=$C
{"name": "Smoke", "seats": 2}
→ 200 {"code": "K7QX2M", "status": "open", "seats": [{"seat": "P1", "kind": "human", "name": "Smoke", "ready": false, "is_host": true, "you": true, …}], "you_are_host": true, "can_start": "need at least two seats", …}

POST /api/tables/K7QX2M/ai
{"cpu": true, "deck": null}
→ 200 {… "seats": [{"seat": "P1", …}, {"seat": "P2", "kind": "cpu", "name": "XMage AI", "ready": true, …}], "can_start": "everyone must be ready"}

POST /api/tables/K7QX2M/ready
{"ready": true}
→ 200 {… "can_start": null}

POST /api/tables/K7QX2M/start
→ 200 {… "status": "playing", "game_id": "2bd64bdad48c"}

GET /api/games/2bd64bdad48c
→ 200 {"game_id": "2bd64bdad48c", "live": true, "status": "running", "seats": [{"seat": "You", "label": "Smoke", "deck": null, "human": true}, {"seat": "AI-1", "label": "Lord Windgrace", "deck": null, "human": false}], "my_seat": "You", "turn": 0, "last_seq": 4, "waiting_on": [], …}

WS /ws/games/2bd64bdad48c?since=0    Cookie: fp_session=$C
← {"type": "seat", "seat": "You", "human_seats": ["You"]}
← {"type": "event", "event": {"seq": 0, "type": "game.created", "data": {"players": ["You", "AI-1"], "seat_labels": {"You": "Smoke", "AI-1": "Lord Windgrace"}, …}}}
← {"type": "event", "event": {"seq": 1, "type": "seat.joined", "seat": "You", "data": {"deck": "Geoff's Daxos of Meletis", …}}}
← {"type": "event", "event": {"seq": 2, "type": "seat.joined", "seat": "AI-1", "data": {"deck": "Nature's Vengeance", "cpu": true, …}}}
← … engine.message "Creating table on the shared engine…", "Table up. Seating players…", "— Turn 1 (…) —"
← {"type": "event", "event": {"seq": 9, "type": "engine.message", "data": {"text": "Table ready in 6s", "setup_seconds": 5.7}}}
← {"type": "event", "event": {"seq": 10, "type": "board.state", "seat": "You", "data": {"board": [{"name": "You", "life": 40, "hand_size": 7, "is_you": true, "hand": [...], …}, {"name": "Lord Windgrace", "life": 40, …}]}}}
← {"type": "event", "event": {"seq": 11, "type": "decision.requested", "seat": "You", "data": {"kind": "confirm", "request_id": "82984a75…", "message": "[T1 ()] Mulligan down to 6 cards? Your hand: …", "options": [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}]}}}
→ {"type": "decision", "request_id": "82984a75…", "choice": "no"}
← {"type": "event", "event": {"seq": 12, "type": "decision.taken", "seat": "You", "data": {"request_id": "82984a75…", "choice": "no", "label": "No"}}}
← … board.state ×3
← {"type": "event", "event": {"seq": 17, "type": "decision.requested", "seat": "You", "data": {"kind": "priority", "context": "T1 Precombat Main/Precombat Main (You) YOUR_MAIN", "request_id": "17418828…", "message": "[T1 Precombat Main …] Play spells and abilities", "options": [{"id": "idx:0", "label": "Azorius Chancery (land)", "ref": {"card": "p30", "kind": "land"}}, …, {"id": "no", "label": "Pass / decline"}]}}}
→ {"type": "decision", "request_id": "17418828…", "choice": "idx:0"}
← … the opponent's turn as engine.message lines, more windows, "— Turn 2 (You) —", "— Turn 3 (Lord Windgrace) —"

DELETE /api/games/2bd64bdad48c
→ 200 {"aborted": "2bd64bdad48c"}
← {"type": "event", "event": {"seq": 53, "type": "game.finished", "data": {"result": "Aborted by player", "aborted": true}}}
```

The same in Python:

```python
from fullpod_server.client import FullPod, PLAY_LANDS, local_owner_cookie

async with FullPod("http://127.0.0.1:8484", cookie=local_owner_cookie()) as fp:
    t = await fp.host_table("Smoke", 2)
    await fp.add_ai(t["code"], cpu=True)
    await fp.ready(t["code"])
    game_id = await fp.start_table(t["code"])
    r = await fp.play(game_id, PLAY_LANDS, until_turn=3, timeout=240)
    assert not r.errors, r.errors
    await fp.leave(game_id)
```

Policies (`client.py`): `PASS` (the do-nothing answer — what the server
itself gives a dropped seat), `PLAY_LANDS` (a land when offered, else
pass), `FIRST`, `random_legal(seed)`, `scripted([...], then=PASS)`; or any
`(request_data, events_so_far) -> option_id`.

CLI: `python -m fullpod_server.client [--base URL] [--token T | --cookie C | --email E]
smoke [--turns N] [--table] [--spawn]` · `play [--game ID] [--config JSON]
[--policy pass|lands|first|random] [--turns N] [--leave] [--events out.jsonl]`
· `events GAME [--since N]` · `reports list|show|take|done|close|note`
(the report queue; `app-health.md` "Working it") · `decks
list|add|link|rm` (the deck shelf on a box; `add FILE --deck-id` replaces a
deck's list from an export, which is what the removed sync did from the side of
the 403 that answers; `decks.md` "The shelf as a CLI") · `credits
list|show|grant` (`credits.md` "Granting") · `status [--json]
[--wait-quiet SECONDS]` (what is live on a box; same record). Without
`--token` (or `FULLPOD_TOKEN`) or `--cookie` it mints the owner cookie locally — except `status`,
which reads a public route and signs in with nothing. `make smoke` = `smoke --turns 3 --spawn`
(`SMOKE_BASE=http://host` to target a running server). Its sibling
`python -m fullpod_server.load --games N [--turns T] [--cpus K] [--stagger S]
[--metrics URL] [--spawn]` runs N CPU games at once and prints what the box
did under them (`engine.md` "Numbers under load"; `make load GAMES=4`).
