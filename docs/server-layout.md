# Server layout (as built, 2026-09-16)

How `server/src/fullpod_server` is put together after the code-health pass
that split a 1625-line `app.py`. What lives where, and the rules that keep
it that way. Code: `app.py`, `services.py`, `deps.py`, `models.py`,
`routes/*.py`, `xmage_game.py` with `seats.py`, `seat_loop.py`, `engine_record.py`.

## Request path

- **`app.py`** builds the app and nothing else: `build_services()`, the
  lifespan (card index, legacy imports, the engine boot in the background,
  the ops loop as a task), the sign-in middleware, `include_router` for
  every domain, the static mount, and the module-level `app` uvicorn
  serves. The ops loop itself is **`ops.py`** (2026-09-17, once it had
  five jobs: the engine watchdog, the stuck-game detector, the daily
  digest, the idle-table sweep, the report sweep) with its own knobs
  (`OPS_INTERVAL_S`, `DIGEST_HOUR`). Module
  constants (`DATA_DIR`, `DISCONNECT_GRACE_S`,
  `DIGEST_HOUR`, `REPORT_*`, `GIT_SHA`) are read **at construction** into
  `Services`, so a test that patches `fullpod_server.app.X` before
  `make_app()` sees its value.
- **`services.py`** — `Services`: the stores (`cards`, `decks`, `ai_decks`,
  `precons`, `printings`, `users`, `allowlist`, `links`, `tokens`, `tables`,
  `flags`), the `registry`, the `engine` switch, and the deploy-time values.
  Methods that need several of them: `status()`, `engine_state()`,
  `await_engine()`, `health()`, `maintenance()`. One instance per app at
  `app.state.services`.
- **`deps.py`** — what a route asks for in its signature: `Svc`, `Ident`,
  `Owner` (Annotated `Depends` aliases), `identity_or_none()` (cookie or
  bearer token, docs/soft-launch-auth.md), the gates — `require_llm`,
  `llm_allowed`, `resolve_cpu`, `require_not_maintenance`, `check_budget` —
  and `public_url` / `set_cookie`.
- **`models.py`** — pydantic request bodies for the state-changing routes
  (account, admin, reports, tables, AI decks, decks, games). `extra="ignore"`
  keeps older clients working; optional fields default to the same "absent"
  the old dict code used. The last two joined 2026-09-17: `GameCreate`
  (`seat: SeatIn`, `opponents: list[OpponentIn]` 1–3, each "one of these
  keys" checked by a validator rather than a discriminator, so the wire
  shape the wizard sends is unchanged; the no-LLM-key coercion to CPU
  seats lives on `OpponentIn`) and `DeckSave` (`paste` present = import,
  else the builder's structured deck). With those, every request body and
  every response is in the OpenAPI document.
- **`routes/`** — one `APIRouter` per domain, none importing `app.py`:
  `system` (status, healthz), `auth` (sign-in, passwords, tokens, `/api/me`),
  `admin` (flags, allowlist, users, health/metrics/alerts, report admin),
  `reports` (filing, the queue, approve, verify), `cards` (lookups,
  printings, precons, usage), `decks` (yours and the AI registry), `games`
  (history, streams, create, pause/resume/leave), `game_socket` (the game
  websocket alone — split out 2026-09-17 when `games` passed 550 lines;
  it imports the visibility rules from `games`) and `tables` (pods and
  the table websocket). Helpers shared across domains
  live with their domain and are imported by name: `routes.games` owns
  `person`, `my_seat`, `may_touch`, `history_visible`, `load_events`,
  `resolve_ai_deck`; `routes.decks` owns `own_deck` and `api_key`.

Rules: a route reads state through `svc`, never a module global; anything
that needs three services is a `Services` method, not a helper that takes
three arguments; a new domain is a new router file, not a longer one.

## One rule for who pilots an AI seat

`deps.resolve_cpu(ident, requested)`: asked for CPU → CPU; asked for an LLM
seat → allowed only with the server key **and** the account's plan, else
refused with the reason (503 / 403); unspecified → an LLM pilot when this
account may have one, else XMage's CPU. Game creation (the wizard names
each seat), adding an AI to a table, and starting a table all go through
it — before this, creation refused, tables silently downgraded, and each
caller of `resolve_ai_deck` computed `cpu` its own way.

## The game driver (`xmage_game.py`, `seat_loop.py`, `engine_record.py`)

`XMageGame._run` was once 344 lines of process acquisition, seat
assembly, deck picking, gameplans, spawns, joins and loops inline — the
hardest code in the repo to change safely. It is a handful of named
steps, each with one job and a docstring:

1. `_assemble_seats(rng)` → `_SeatPlan` (who sits where, with which deck
   and engine username; sets `ai_seats`, `human_user`, `display`, `seed`).
2. `_announce_seats(plan)` — `game.created` / `game.resumed` and the
   `seat.joined` events, the record everything downstream derives from.
3. `_prepare_gameplans(llm_seats)` — cached per decklist, in parallel.
4. `create_game` on the engine (`engine.md`): every seat, the seed, the
   game dir for the record, `replay_from` on a resume; then a pilot task
   per LLM seat.
5. `_play(started)` — the engine-record tail (and the replay watch) plus
   one `human_loop` per human seat to the end; the winner reaches the
   stream. `_cleanup` sends `end_game`.

Since 2026-09-17 the driver's two halves that every engine change and
every runtime change touched are their own modules, each a set of
functions taking the game as the first argument: `seat_loop.py` (the
human seats — `human_loops`, `human_loop`, `emit_board`, `relay_chat`:
ask the engine, auto-pass the trivial windows, route the rest through
the DecisionRouter, answer, relay what the engine said) and
`engine_record.py` (`tail_engine_events`, `drain_engine_events`,
`forward_engine_event`, `watch_replay`, `emit_finished_from_host`: the
engine's own record into the stream). `seats.py` holds `HumanSeat`,
`AISeat` and the seat constants the three files and the pilot share.
`board_text.py` is what `emit_board` takes out of a board before the
append: the printed rules text the card index supplies (#78);
`face_down.py` what it adds — a face-down card's kind and, for its
controller, its printed name — and what every other viewer's read takes
back out (#83).
What those modules read and write on the game is plain state (`display`,
`finished`, `engine_offset`, `replay_failed`, `started`), and the two
socket calls the seat loop and the pilot both make are `next_decision`
/ `answer` on the game. `xmage_game.py` keeps the seating, the
announcement, the gameplans, `create_game` and cleanup.

Proven by the unit suite plus real-engine smoke games — solo and a hosted
table — to turn 3. The suite stubs the driver everywhere but
`tests/test_seat_assembly.py` (2026-09-17), which runs `_assemble_seats`
itself against a fake precon directory (`XMageGame.precons`): random
precons distinct per seat, per-game engine usernames, labels and the
display map, a guest seat, a registry deck, the deck hashes and the seed
a resume keeps. The driver takes opponent specs as given — the no-key
coercion to CPU seats is `models.OpponentIn`'s, before the driver.

## Response shapes (`shapes.py`)

Every JSON route's return annotation is its response model, a `TypedDict`
in `shapes.py` (2026-09-17): FastAPI validates the dict the route builds
against it — a key with the wrong type is a 500 in the test suite
(`tests/test_shapes.py` hits every read route and the record-building
writes), never a silently wrong field in a browser — and publishes it in
the OpenAPI document the client's types are generated from ("Client"
below). The rules: a key the shape doesn't name is dropped from the
response, so a shape names every key its route builds; a record that is
genuinely open (a problem report, a log line, an AI deck record) says
`extra = "allow"` and names the keys the client relies on; routers import
the module as `S` (`-> S.GameSummary`) because several shapes share a
name with a request model in `models.py` or a dataclass. Routes that set
a cookie take FastAPI's `Response` parameter and still return the dict;
the two non-JSON routes (the sign-in redirect, the table QR) declare a
`response_class` so the document doesn't claim a JSON body for them, and
`test_openapi_types_every_json_route` keeps it that way. What validation
found on the first pass: the health row's event age is a float, and the
card index's text columns are always strings ("" when Scryfall has none),
which the client had typed as nullable.

## Client

`web/src/api.ts` has one `get` / `post` / `patch` / `del` each; every call
is one line and the wrapped responses are typed at the call
(`get<{ decks: DeckSummary[] }>`). The four raw `fetch` uses left are on
purpose: the 401-aware `getMe`, `logout`, and the fire-and-forget deletes.
The lobby footer carries the Scryfall attribution and the unofficial-fan-
content line (`deploy-fly.md` §2).

The game view is `GameView.tsx` plus `web/src/game/` (2026-09-17), split
where the concerns were: `useGameRecord` (everything derived from the
event stream — board, labels, the pending decision, the stack, who the
table waits on; no state of its own), `useCardReader` (the printed-card
cache, chosen printings, the badge lookups, peek / sheet / log mention),
`useDecision` (the pending decision as board controls: refs, the combat
multi-select, what a tap means, the marks; returns `DecisionControls`),
`useBoardMotion` (the rect capture and animation), `DecisionPanel.tsx`
(the action bar for on-board kinds, the button panel for the rest, the
amount widgets). `GameView` keeps the socket, settings, keyboard, header
and layout. The websocket itself is `useGameSocket` in `api.ts`.

Protocol shapes are generated from the server (2026-09-17): `make types`
prints the app's OpenAPI document (`python -m fullpod_server.openapi`, an
engine-less app under a throwaway home) and runs `openapi-typescript`
over it into `web/src/types/openapi.d.ts`, committed, and CI regenerates
it and fails on a diff (`--default-non-nullable=false`: a request field
with a server default is optional to send). The five hand-written files in `web/src/types/`
are now mostly aliases onto it — `export type Card = components["schemas"]["Card"]`
— one file per domain (`decks.ts`, `lobby.ts`, `health.ts`; `game.ts`
for the event envelope) so every component still imports from
`"./types"`. What is not a REST response stays hand-written there: the
board shapes in `board.ts` (`board.state` is the engine's), and the
decision, stack and websocket messages in `game.ts`. A new route's shape
is added on the server ("Response shapes" above) and reaches the client
by `make types`; a hand edit to `openapi.d.ts` is lost on the next run.

Styles are one file per feature, imported from `main.tsx` in cascade order
(split 2026-09-17): `app.css` is the base — tokens,
controls, card images, the bottom sheet and card reader, `.badge`, `.pip`,
the spinner, the settings sheet — and everything shared by two views;
then `lobby.css` (play tab, wizard, precons, tables, history + replay,
login / admin, account), `deckbuilder.css` (and the printings picker),
`board.css` (the whole game view: grid, header, board, table ring, zones,
decisions, log, stack, motion), `report.css`, `health.css`. A rule goes
in the file of the view that renders it; a rule two views share goes in
`app.css`, which is why the base is imported first (a feature rule wins a
tie). Each mobile breakpoint lives in the file of the rules it overrides.

## Numbers

Before → after: `app.py` 1625 → 280 lines; the largest route file
(`routes/games.py`) 436; `XmageGame._run` 344 → 14 (+7 steps of 15–120);
`api.ts` raw fetches 54 → 4; routes taking `payload: dict` 23 → 2.
