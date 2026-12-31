# Game runtime — design (as built, 2026-09-17)

How a game is created, seated, kept hot, kept alive and torn down. Server
code: `routes/games.py`, `services.py`, `models.py` (`GameCreate`), `seat_engine.py` (the engine JVM +
its socket client), `xmage_game.py` (driver; `seat_loop.py` the human seats, `engine_record.py` the engine's record), `pilot.py` (LLM seats), `features.py`, `sweep.py`; client:
`NewGame.tsx`, `GameView.tsx`.

## Creating a game

`NewGame.tsx` is a sheet reachable from any lobby tab: Mode → Your deck
→ Opponents (1–3 AI seats; each random precon / bracket 1–5 / a specific
precon / a generated deck; ✦ marks a bracket with no deck yet, which
generates on start) → Start. Lobby "Play" and "Quick game", a deck card's
Play, and a deck view's **Play** open the wizard pre-filled; a precon or
generated-deck row opens the deck itself, not the wizard (`docs/decks.md`
"Opening a deck read-only"). Seats default to a random precon.

Your deck is one **Decks** list (`DeckList.tsx`, 2026-09-17, owner
ask): your decks first, then "Random precon" and the precons, one filter
over all of it, the current pick outlined. The pod table
(`PodTable.tsx`) shows the same list for a seat's deck, so a seat picks
the way a solo game does; before, it was buttons plus a precon typed by
name into a datalist. There is no "no decks yet" apology — most people's
first game is a precon and they are right there. That change was
presentation only; the seat shape has grown one kind since — `ai_deck_id`,
a generated deck you pilot yourself, from a deck view's Play (2026-09-19).

## Table rules (2026-09-17)

Four rules a table sets, the same control (`TableRules.tsx`) in the
wizard's Opponents step next to "who can watch" and on the pod table
(the host sets them while the table is open, `POST
/api/tables/{code}/rules`; guests see the choice read-only). They travel
`GameCreate.rules` / the table record → `registry.create(rules=)` →
`Game.rules` and `XMageGame.rules` → the seat host's `create_game`
(`free_mulligans`, `starting_player`) → `GameHost.Config` (engine
`pin/2026-09-17q`), and are recorded on `game.created.rules`, so every
viewer and the replay know; the game header shows what differs from the
rulebook ("1 free mulligan · roll-off · no chat"). `models.TableRules`
validates; unknown values fall back to the engine's own. `chat` is the
one rule the engine never sees ("Player chat" below): the server reads it
off `Game.rules` when a message arrives.

- **Mulligans** — London, as XMage's `GAME_DEFAULT` always was (draw
  seven, bottom one per mulligan taken), with the table's free count:
  0 as the rule is written, or 1 (the common multiplayer table rule,
  and the app's default). Verified through the seat host (`TableRulesTest` in the engine): with
  one free, the first ask is "Mulligan for free, draw another 7 cards?",
  the next "Mulligan down to 6 cards?", then "Select a card (1 more) to
  put on the bottom of your library" as a required `GAME_TARGET` over the
  hand — the client renders that like any target pick (options carry the
  card refs) and an LLM pilot answers it like any target question
  (`pilot.routine` decides the yes/no by land count; XMage's AI plays its
  own cpu seats) — then "Mulligan down to 5 cards?", six cards kept.
  Vancouver/Paris are not offered.
- **Who goes first** — *Host chooses* (the first seat gets the
  "starting player" question; what the engine did before), *Coin toss*
  (XMage's toss picks who chooses), *Roll-off* (everyone rolls a d20,
  highest goes first, ties re-roll among the tied, each round a log line
  everyone sees: "CPU rolls 17, You rolls 5", "CPU goes first") or
  *Random* (a seat, no prompt). Roll-off and Random are
  `GameOptions.StartingPlayer` in the engine, decided in `GameImpl.init`
  after the game's generator is bound, so a seeded game rolls the same
  dice on replay.
- **Chat** — the table's text channel, on by default ("Player chat"
  below). Only the pod table offers the toggle: a solo game against AI
  has nobody to turn it off for, so the wizard leaves it on and shows no
  control.
- **CPU speed** (2026-09-29) — how long each XMage-AI think may run:
  Quick (2 s, the default), Normal (4 s), Patient (8 s); shown only when
  a seat is XMage's AI. It reaches the engine as each `cpu` seat's
  `max_think_secs`, and is the one table rule that changes after the
  start: the host's game-header control and the waiting bar's "Faster
  CPUs" (`POST /api/games/{id}/cpu-speed`, recorded as `rules.changed`,
  which a resume lays over `game.created.rules`). `ai-opponents.md` "CPU
  speed".

`POST /api/games {seat, opponents[], player_name, visibility}` (`models.GameCreate`;
the flat pre-wizard aliases were dropped 2026-09-17, nothing sent them). The driver seats
1–3 AIs with per-seat engine usernames, decks, gameplans (generated in
parallel) and pilots; seat ids are `AI-1..3`; every seat is in the
engine's `create_game` call; `game.created.format` says "Commander (N
players)". Multi-human tables are in `multiplayer-pods.md`.

## Player chat (2026-09-19)

Owner: "the lobby should make this configurable (so it can be disabled)
but enabled by default. spectators should see the chat but not be able to
participate." The people at a table talk to each other over the game
websocket; the engine's own `[System]` lines are a different thing
entirely (`engine.message`, "The engine's own messages reach the board").

- **It is an event, not a side channel.** `{"type": "chat", "text"}` on
  the game socket appends `chat.message {text, name}` with the sender's
  seat under the same append lock as everything else, so `?since=`
  resume, `GET /api/games/{id}/events`, the game log, the replay and a
  share link carry it with no further code. Nothing edits or deletes a
  message: the stream is append-only and the record is the record.
- **Who may send** (`routes/game_socket.py`, each refusal the socket's
  `{"type": "error"}`): a seated human, and nobody else. A spectator
  reads and never writes; a seat that is out of the game (`seat.out`)
  still talks — it is still at the table; a table whose host set
  `chat: false` refuses even a seated human, so a hand-rolled client
  cannot get around the choice; a finished game refuses everyone, because
  a finished game is a record, not a room. AI and CPU seats never send
  one (model policy: no spend on flavour).
- **Limits**, table manners rather than configuration, so they are
  constants in the socket module: a message is trimmed, 1 to
  `CHAT_MAX_CHARS` (500) characters, and a seat may send `CHAT_BURST` (5)
  in `CHAT_WINDOW_S` (10 s). The window is per seat rather than per
  socket (`Game.chat_allowed`), so a second tab is not a second voice.
- **A refused line is not a lost line.** Each refusal is
  `{"type": "error", "kind": "chat", "message"}`, and the client puts the
  text back in the composer with the reason under it (`api.ts`
  `chatRefused`, `Chat.tsx`) — the rate limit is the one refusal a real
  player meets, and five short lines in ten seconds is easy, so it must
  cost nothing but a pause. A send while the socket is reconnecting is
  refused the same way, by the client itself.
- **Who may read** is exactly who may read the game (`may_see`): chat is
  public to the room by definition — no hand-stripping applies — so a
  private game's chat reaches the people who can read the game and nobody
  else, and a watcher whose access the host revoked loses it with their
  socket (`multiplayer-pods.md` "Visibility").
- **Checked in real browsers**: `server/tests/e2e/chat_in_browser.py`
  (needs the built engine and `web/dist`) plays a two-seat table and opens
  three Playwright pages — host, friend, spectator-by-code: the host's
  line lands in every panel and in the game log, and the spectator has no
  composer.
- **The panel** (`Chat.tsx`, in the rail beside the game log;
  `board-ui.md` "The table's chat") shows the conversation with a
  composer for a seated human, and the same conversation without one for
  a spectator. A game whose rules say `chat: false` shows no panel at
  all. The lines are also in the game log, because they are events.

## Always-hot engine

One engine JVM per box (`seat_engine.SeatEngine`: `mage.player.seat.SeatHost`
from our XMage fork, `engine-fork.md`), started in the background at boot so
uvicorn listens in ~2 s (Fly's proxy 502'd cold wakes while a JVM booted).
It scans the card DB (pre-built in the image; ~4 s warm) and prints
`SEATHOST_PORT=`; from then on a game is a `create_game` call over the
loopback socket — the players are seated in-process (`SeatPlayer` for
humans and LLM pilots, `ComputerPlayer7` for CPU seats), so there is
nothing to warm and no pool. The driver holds one socket connection per
game; each seat's loop is `next_decision` (long-poll) → `choose_action`.

Measured on the dev box (2026-09-16): app start → engine ready 5 s; game
created 0.0 s; first decision **0.1–0.4 s**. A gameplan cache miss still
adds 30–60 s (Sonnet). The engine itself: `engine.md`; what it replaced
and why: `rearch.md`.

## Status, health, features

- `GET /healthz` — liveness only (200 unless the engine is `down`).
- `GET /api/status` — `{features:{llm, maintenance}, engine:
  ready|warming|down|off, games_running}`. Public (no auth).
- Game creation on a not-yet-ready engine is **held** (`_await_engine`, up
  to 150 s) rather than bounced; the wizard/table show "Warming up… starts
  automatically". 503 only when down or far too slow.
- `features.py`: LLM features are on exactly when an LLM provider has a
  key (`ANTHROPIC_API_KEY` or `OPENROUTER_API_KEY`; env, or `.env` at the
  repo root on a dev box; set it to "" to force off — `llm-providers.md`).
  Without one every opponent is coerced to the
  CPU pilot, no budget checks, no "(CPU)" suffix, and no
  key is needed to boot or play. The client hides the pilot
  toggle, ✦ hints, the usage pill and the generator; a "Warming up the
  engine…" pill polls `/api/status`.
- Owner-toggled feature flags (`flags.py`, Admin page): `maintenance`
  pauses new games; the rest are in `soft-launch-auth.md`.

## Plans

Per-account `plan` (`free` | `supporter` | `pro`; owner always pro; new
accounts free) — `plans.md`. CPU games are unlimited on every plan; LLM
seats, generation and reviews need a paid plan or a balance, else 403.
`/api/me` reports `plan`, `llm_allowed` and `ads`; the client shows the LLM
option **greyed with a lock** rather than hidden.

## Decisions in play

- **An answer is one the question takes** (2026-12-21, #114). The
  socket's `decision` message is the one place a browser's text becomes
  a seat's answer, so it is checked there (`DecisionRouter.offers`): one
  of the request's option ids, or an answer the client composes from
  them that the seat loop's `accepts_answer` allows for that kind of
  question — `atk:` at declare attackers, `blk:` at declare blockers,
  `amt:N` inside the engine's bounds, `amts:` with one number per item,
  `pay:` from offered sources, `auto:N` on an offered trigger, `always:`
  on an offered yes/no. Anything else gets an `error` frame and the
  question stays pending. The server's own markers (undo, take back,
  pass until, repeat, concede) are not answers a browser types: each has
  its own socket message or route, which builds the marker itself. The
  seat loop guards its parsing too: an answer that still does not parse
  is said to that seat ("That answer isn't one this question takes") and
  the question asked again, and a log label that can't be worked out
  falls back to the answer — so one seat's bad answer never raises out
  of its loop, which would end every seat's (`human_loops` stops the
  table at the first loop that ends).
- **Smart stops** (Arena-style, default): the human is asked only at main
  phases, declare attackers/blockers, end of turn and when the stack is
  non-empty; "full control" asks at every window. Empty priority windows
  (nothing castable) are auto-passed server-side
  (`is_empty_priority_window`) while still refreshing the board. A held
  Pass arms a temporary per-seat override past those stops to a chosen
  window ("Pass until…", `board-ui.md` "Hold Pass"). **The engine passes
  first.** `HumanPlayer.priority` answers an empty-stack window itself
  unless the step is one of the user's phase stops
  (`UserSkipPrioritySteps`, XMage's "Phases" checkboxes: the two mains
  and the combat steps by default), so the server only ever sees the
  windows the seat lets through. The seat asks at Begin Combat and End
  Turn on either turn too (`pin/2026-09-18u`, 2026-09-19: before it, no
  seat had ever seen either — every golden was without them — and the
  End Turn stop below, and "pass until X's end step", had nothing to act
  on); upkeep, draw and end of combat stay the engine's to pass under
  the default stops. **Full control turns every step on in the engine
  as well** (`pin/2026-09-19a`, `SeatPlayer.setFullControl`): upkeep,
  draw and end of combat reach the seat then, so "asks at every window"
  is true end to end — the way to act in your upkeep (a Top before the
  draw) or at end of combat. Two windows are stops on a condition
  (2026-09-18, the engine-vs-product pass; Arena stops wherever you hold
  an instant-speed play, XMage's client wherever its checkboxes say):
  - *Beginning of combat*, either turn, when the seat has a non-mana
    play. The engine lists only what is legal now, so at that step a
    play is instant-speed by construction: the tapper's window — tap
    their attacker before attacks are declared, their blocker before
    yours. A window with only lands to tap is still passed.
  - *Declare blockers on an opponent's turn* once a creature of this
    seat's is blocking (`has_own_blocker`: the `combat` groups against
    the seat's own battlefield): the defender's window for a pump, a
    fog or a trick after blocks. Before this, blocking then casting a
    combat trick needed full control.
  Pilots keep Begin Combat off (`should_auto_pass(..., begin_combat=False)`):
  a model call per combat with an instant in hand is the cost, and the
  after-blocks stop they get. Upkeep is never a stop: a stop there would
  fire every turn, and an upkeep trigger on the stack asks anyway.
- **"You still have mana in your mana pool and it will be lost. Pass
  anyway?"** is the engine's question whenever it passes a window for a
  person's seat with mana floating. It is asked only when passing would
  really lose some (`SeatPlayer.passWithManaPoolCheck` empties a copy of
  the pool, every duration and "doesn't empty" effect applied). XMage's own
  check ignores durations, so Savage Ventmaw's mana, kept until the end
  phase, was "lost" at every pass of its attack (#53, pin 2026-10-02b).
  A No opens the window the engine was passing, and the driver asks it
  instead of passing it again (`declined_mana_loss`); a "Pass until…" hold
  is dropped with it. Before this, a No at a window that isn't a stop was
  passed straight back into the same question, nine times in the
  reporter's game.
- **Your own cast is not a stop** (owner decision, 2026-09-18;
  `pin/2026-09-18e`). The window right after your own cast or non-mana
  activation — "Play instants and activated abilities" with your own
  spell on top of the stack — is passed by the engine itself, the way
  XMage's client and Arena do it: `SeatPlayer` turns on HumanPlayer's
  `passPriorityCast` / `passPriorityActivation`, which
  `UserData.getDefaultUserDataView()` leaves off and which the smart
  stops could never skip (a non-empty stack is "something to respond
  to"), so every cast with an instant in hand cost a second tap. Pilots
  get the same and save a model call per cast. Tapping your own sources
  at priority is a mana ability and never trips it. **Full control is
  how you hold priority**: the toggle has an engine half now —
  `set {full_control}` (`XMageGame.set_full_control` → `GameHost.setFullControl`)
  turns the flags off for that seat, so under full control the seat is
  asked with its own spell on the stack; tap F, cast, respond, tap F.
  Every golden was re-recorded (only those windows disappeared — same
  casts, attacks and blocks in each), and a record from before the pin
  no longer resumes past its first cast.
- **Blockers are engine-verified**: the callback does not carry per-blocker
  legal attackers, so the driver diffs the requested `blk:` pairs against
  the `combat` groups in the next result and posts "X can't block Y — the
  engine left it unassigned" for any pair XMage dropped. (A per-blocker
  legality hint the fork once published was dropped on 2026-09-17: the
  engine's own next question already lists only legal attackers.)
- **Loop detector** (2026-09-19): a banner that notices a seat going in
  circles, and nothing more. The key is the action, normalised —
  `(action_type, message, the sorted names on the menu, the name of the card
  picked)`, no engine object ids anywhere (`bridge_protocol.loop_key`): a
  loop that mints a permanent every pass writes a fresh id into the menu and
  into the answer, so the raw question-and-answer key the goldens' recorder
  uses never fires on one, and an exact state hash never repeats either — the
  life total or the token count moves each pass, which is what makes the loop
  a win. Passes are not counted, and neither is a bare `yes` (a full-control
  turn is ten passed windows in one seat's turn, and paying an opponent's
  Rhystic Study four times is a tax, not a loop — a real iteration contains a
  named action), an entry of a list question (a colour of mana, a creature
  type) or a player: a loop asks for those every time round, and "Blue 4
  times" names nothing that is looping. What is counted is a human seat's answer the engine
  **accepted**, after the auto-passes and after `game.answer` said yes
  (`seat_loop.say_loop`): a cast the engine rejects and the person picks again
  is a rejection, and the goldens' only near-misses are exactly that. What
  **resets** is any seat's answer at all, the AI seats' included — every
  answer the engine is given goes through `XMageGame.answer`, which feeds
  `LoopWatch.answered`. That asymmetry is the whole of the watch being one per
  table: a person looping at a table of pilots is the case it exists for, and
  the pilots' answers are the only thing that can end "with nothing between"
  there. It also resets at a turn boundary. The fourth repeat
  posts `loop.detected {key_label, repeats}` for the record and one
  `engine.message` for the person ("Looks like you've gone infinite — Kiki-Jiki,
  Mirror Breaker 4 times with nothing between."); the client draws it over
  the table until the turn ends or it is dismissed. **One banner a loop, not
  one a key** (2026-11-28, #99): a seat is told by the count once a turn —
  the first action to reach four — and after that only by a round it is
  offered that the banner does not already name (below). Each key had its
  own banner at first, and every name a loop picks reaches four within a
  round of the first: report ffeb05e591's one loop was eleven banners, and
  that game twenty-six.
  Both are seat-scoped and `games.redact` drops both from every other seat's
  socket and REST read — `key_label` is the name of a card that is as often as
  not in the looping seat's hand, so the privacy is server-side and not the
  client's log filter.
  Four is the count's threshold: over the nine goldens' 1,691 recorded
  decisions (2- and 4-seat games, no combo in any of them) this key fired
  nothing at three repeats and above, and over today's eleven and 1,805
  nothing at two either — but the goldens are pilot-played, with no mana
  tapped by hand in any of them, which is thin ground to lower a count on:
  it stays at four, and what comes sooner is the round (below).
  `test_bridge_protocol.py` holds that zero, and that no round is read at
  any recorded answer — a new golden that trips either is a false positive
  to fix, not a golden to re-record. That replay counts every seat's recorded row,
  which is more than ships (the rejected retries included), so its zero bounds
  the live one; with the resets taken away it is 6, all of them one scripted
  seat re-picking a rejected cast, which is why the reset is fed from every
  seat and the count only from what the engine took. **The banner itself acts
  on nothing**: no concede offered to anyone, and the opponents are not told.
- **Repeat ×N** (2026-11-24, #91): the half of the detector that acts, built
  once the banner had fired on a real game — report bbfbda853c, Kinnan and a
  Basalt Monolith, the untap activated 38 times by hand. The 2026-09-19
  decision held it back until then ("the expensive half is what to do once it
  fires").
  **It executes nothing.** The engine owns legality, so a repeat is the
  driver giving the engine's own questions the answers the person gave them,
  one accepted answer at a time: every one is an ordinary `decision.taken`
  sent through `XMageGame.answer`, so the log, undo, the record and a replay
  need nothing new and cannot tell a replayed answer from a hand-played one.
  **The round is read off the answers, not off the banner's count.** The
  banner counts one action, and a round can hold it twice: Basalt Monolith is
  picked to tap and picked again to untap, on a menu that reads the same both
  times, so the banner's fourth pick is the second round half done. The watch
  keeps every answer the engine accepted from the seat, in order
  (`LoopWatch._steps`: the payment and a pass are part of going round, though
  neither is ever counted), as `LoopStep`s — the question (`question_key`: the
  detector's key, plus the menu by its labels, the window and the stack
  without ids) and the answer by name (`yes`/`no`, the label picked, the
  labels paid with). The round is the period that explains the longest run of
  the latest answers, the shorter of two that explain the same
  (`LoopWatch.iteration`): tap-tap-untap is three steps, not the "tap" its
  last two answers look like. It is offered only when every step can be
  given again — attackers, blockers, an amount and an answer the engine was
  told to remember for good cannot, and a round with one is never offered.
  The first time it is there, `loop.repeatable {steps}` says so (once a
  round a turn; seat-scoped and dropped from other seats' reads like the
  banner), and the client's banner grows "Repeat ×N" (default 10, at most
  `REPEAT_MAX` = 100 a go).
  **The round does not wait for the count** (2026-11-28, #99, report
  ffeb05e591: Great Oak Guardian soulbonded to Deadeye Navigator, blinked 23
  times by hand in a turn of 893 answers, and never offered). It was offered
  only to a seat the banner had fired for, and a round of ten answers with
  no action taken twice in it is gone round four times before any key
  reaches four. The round is its own evidence: a menu, a stack and a window
  that read the same after the round as before it are a state that came
  back, which an ordinary turn does not do — a cast leaves the hand and a
  tapped land leaves the menu. So a round is offered at its second identical
  pass when it has more than one answer and a cast, an activation or a land
  among them (`LoopStep.acts`; lands tapped in turn have none), and a round
  of one answer, or one with no such pick, still waits for the count to fire
  on something in it. The reporter's "two iterations" is this, not a lower
  count. The offer brings its own banner when the seat's does not name the
  round yet (`LoopWatch.banner`: `loop.detected` with the round's activation
  and how often it has been taken), because the client hangs "Repeat ×N" off
  the banner. Replayed over that game's own questions (the hold's passes
  stood in for: the stream records the pass, not its window), the Guardian
  round — fifteen answers — is read at event 678, its second pass, where
  live nothing was offered until 2304; and the round's answers are the ones
  the person went on to give for the next three rounds and, read again at
  1083, for the eleven after that.
  **Two things that are part of going round, and were not** (same report):
  "Auto-order" on a trigger-order prompt is `{choice, remember: "rest"}`,
  read as a remembered answer and so as one that cannot be given again — but
  a permanent that re-enters with two triggers (Soulbond and its own) asks
  their order every time. It is kept as the label of the trigger put first,
  whose rule text tells two triggers of one source apart, and replayed as
  `auto:<its index now>`. And **an "until the stack resolves" hold is a step,
  not a break**: the pass that arms it and every pass it then gives are fed
  to the watch like a pass by hand (`seat_loop`, the two places a hold
  passes), where arming any hold used to `forget` the round — the reporter
  armed one every iteration, so no round was ever whole — and its own
  passes were never steps, so a repeat would have met the triggers' windows
  with no answer. A hold over other seats' turns (`my_turn`,
  `prev_end_step`) still ends the run. A repeat drops the seat's hold when
  armed and passes each of those windows itself.
  **Arming** is the marker mechanism `pass_until` and `undo` use: the socket's
  `{"type": "repeat", "times": N}` answers the pending decision with
  `__repeat__:N`, and `seat_loop.arm_repeat` builds a `Repeat` — if that
  question is the round's next one. Otherwise it says there is nothing to
  repeat and the question is asked again; a resume starts the watch afresh, so
  a round offered before a park has to be gone round again.
  **Replaying**: at each question the seat would have been asked, the loop
  takes the next step's answer if — and only if — the question is the one that
  step answered (`replay_choice`), resolving the names back to this window's
  indexes (a payment that names two Forests takes two of them; a pool colour
  is taken as often as it is named). **It ends**, and the question is the
  person's as usual, at the count; at a question the round has no answer for —
  a trigger, an opponent's spell on the stack under the same menu, "mana will
  be lost", the engine's own "Draw game because of infinite looping?" below,
  which is never answered for anyone; when the engine rejects an answer; when
  any other seat answers (`LoopWatch.interruptions`, fed by
  `XMageGame.answer` like the reset); at the next turn; and at the person's
  Stop (`{"times": 0}`, `Game.stop_repeat`, which answers nothing). One
  `engine.message` says it started (`repeat: {times, steps}`) and one how it
  ended (`repeat_ended`, `done`, `times`: "Repeated the Basalt Monolith loop
  3 of 10 times — another seat acted"); the client shows "Repeating… · Stop"
  between them. Every other reader gets both lines with the count only
  ("Repeating a loop ×10", no `steps`; `games.public_repeat`, #126), as the
  banner and `loop.repeatable` are not sent to them at all. A take-back, a refused undo or arming a hold over other seats'
  turns breaks the run the round is read from (`LoopWatch.forget`). An
  undo that goes through takes the seat's counts with it as well
  (`LoopWatch.rewound`, #138): what the seat did since the point it rewound
  to never happened, and a rollback to the start of the turn comes back to
  the same turn number, so the per-turn reset would not clear them — the
  fourth replay of one land play across undos read as a loop (report
  0480136cda).
  **The CPUs wait through a repeat as through a hold** (2026-11-27, #97,
  report e7b56107d8: "it pauses to let my opponents respond to every one").
  Every activation of a loop goes on the stack and the engine gives each CPU
  priority over it, so a ×100 is three hundred CPU thinks. Each replayed
  answer is sent `held` (`engine.md` "The CPU's think", the window ceiling):
  nobody is asked while a repeat runs, so the CPUs' window goes on across the
  whole run, and once they have spent the ceiling (8 s) in it each further
  think is capped at the 1 s floor. Sent plain, as they were at first, every
  answer ended the window and each think had the table's full cap again. The
  engine reads `held` on any answer, not only a pass: a harness run with every
  answer held (a cast, a target, an attack, a yes/no among them) cut one
  window across all nineteen. What a seat looked at during the run stays on
  its results until the person's own next answer, as through a hold.
  Not done, and why: dropping the CPUs' cap to the floor for the length of a
  repeat (`set max_think_secs` on arming, the table's speed re-sent at every
  way a repeat ends) would save at most the first ceiling's worth of thinking,
  a few seconds once, for state that a missed ending would leave a table's
  CPUs stuck at; and a memo for an activated ability the same seat has put on
  the stack N times running is the engine's (`SeatCpu`, whose memo covers an
  opponent's triggered ability), left for a report that shows the floor is
  still too slow. The reporter's own shape, asking the opponents once whether
  they would respond to any of the hundred, has no equivalent for a CPU, which
  decides per priority.
  Known limits: the round is an exact match, so a person who taps their
  mana in another order each time round is offered nothing until two rounds
  running are alike; an offer proves nothing about the loop — an ability
  activated twice from floating mana, on a menu that did not move, reads as
  a round and gets the banner's "gone infinite" two activations sooner than
  the count gave it, and its repeat ends when the mana does (the payment is
  then another question); the repeat lives in the driver's memory, so a park ends it
  without a closing line (the client reads a park as its end); a loop whose
  menu grows every round (a card drawn, a token made that the menu lists) is
  a different question each time and is neither detected nor repeatable; the
  pilots are not counted and cannot repeat; and every other seat's answer —
  a person's pass, a pilot's — breaks the run, so a loop that uses the stack
  is detected and offered only where the other seats are the engine's CPUs,
  which pass inside the engine.
  **The engine's own loop detector is a different thing.**
  `GameImpl.checkInfiniteLoop` counts resolutions where the stack never got
  shorter and **resets the moment any player's life goes down**, so a winning
  loop never trips it; past 15 it asks every player in range "Draw game
  because of infinite looping?", which reaches our seat as an ordinary
  `GAME_ASK`. It is a safety net against a hung game offering a draw, not a
  shortcut, and it is not what the banner is reading.
- **Mana colour auto-pick** (fork, `ManaColorChooser`): the engine already
  auto-taps; the only prompt was a two-colour cost payable by an any-colour
  source (Command Tower + `{U}{B}`), where the wrong pick strands a pip.
  The chooser answers with the needed colour the other untapped sources
  can't produce, else any needed colour; other prompts are untouched.
- **Undo**: websocket `{type:"undo", turns}` answers the caller's pending
  decision with `__undo__:N`; the driver sends the engine `rollback`
  (`GameHost.rollback` → `game.rollbackTurns`; CPU and pilot seats are
  never asked) and takes the next decision. **At a table with other
  people it asks them first** (2026-09-18; XMage's rollback-permission
  dialog, which the sweep found we had dropped): `seat_loop.table_allows_undo`
  posts `undo.requested {by, turns, where}` and asks every other human
  still in the game through the router — a confirm ("Jon wants to undo
  to the start of last turn — allow it?", ids `undo:allow` / `undo:deny`)
  laid over whatever that seat was asked, which the client now handles
  by showing the newest *unanswered* request rather than hiding an older
  one behind an answered newer one. All must allow (`undo.allowed`, then
  the rollback); the first deny cancels it (`undo.denied {denied_by}` and
  a log line "Undo denied by …") and the requester's own question is
  asked again. A seat that is out isn't asked; one whose person has
  dropped (the disconnect grace) or whom the host skips is answered with
  the router's safe default, which for this question is its own `default`,
  Deny (#123: it was the first option, Allow, so a host could skip a
  guest's veto through their own undo). The requester's waiting bar reads
  "Asking the table to allow the undo…" meanwhile. The engine
  forgets the question the seat held when it rolls back (`pin/2026-09-17r`):
  `rollbackTurns` aborts the player's wait and asks afresh from the
  restarted turn, and until then `awaitDecision` handed the dead question
  out again — the player saw the pre-undo prompt and clicked Undo twice
  (report `009462e808`). Client: "↶ Undo" in the game header (tap = start
  of this turn; long-press = previous turn), enabled while the game waits
  on you. XMage only honours it while you hold priority.
  **Take back** (2026-09-18, `pin/2026-09-18t`) is the smaller undo,
  XMage's own `UNDO`: mana tapped at a priority window — a misclicked
  land, mana floated for a spell then thought better of — is untapped
  and gone, by "↶ Take back" on the action bar (websocket `take_back`,
  the same marker mechanism; the engine renders the same window again
  over the restored state and the log says "You takes back the mana
  they tapped"). It is offered while the engine's bookmark stands
  (`can_take_back` on the request): until you pass, play a land, or
  complete a cast or activation. Those reset it — in this XMage a spell
  on the stack is never undone, only backed out of mid-payment (the mana
  prompt's Cancel), and the engine-UI survey's "same in effect" row was
  corrected to say so. Neither undo is in the record: a resume replays
  the decisions as answered, so a game paused after a rollback or a
  take-back may diverge on resume (a known limit, both).

## Who the table waits on (2026-09-22)

The waiting bar names what the game is waiting for. Another person at the
table: their unanswered `decision.waiting` ("Waiting for Bob…",
`multiplayer-pods.md`). An XMage CPU thinking for more than 1.5 s, or the
engine writing its saved board: the newest `engine.busy` since the last
question (`useGameRecord.busy`), "Waiting for Riku of Two Reflections
(CPU)… 12 s" with a clock that ticks each second, or "Saving the game…".
Before, a CPU wait always read "Waiting for the opponent…": `waitingOn`
only knows human seats. The driver asks the engine with `busy_ms` 1,500 on
every `next_decision`, so a think that ends sooner never reaches the stream
and the bar keeps the generic line (`engine.md` "The server side").

## Lifecycle

- `POST /api/games/{id}/pause` parks a resumable game (Pause in the game
  header); `DELETE /api/games/{id}` aborts: cancels the driver, which ends the
  game on the engine (`end_game`) and cancels the pilots — the headless
  client's `--leave` and the owner's tools, not a button any more (below).
  App shutdown parks what it can instead of aborting it ("A promotion parks
  live games" below).
- **Leaving and conceding** (owner decision, 2026-09-17). They were one
  button that aborted the game; now they are two things. **Leave** is
  just going back to the lobby: the socket closes, the seat stays yours,
  History shows the game live with Rejoin, and what the game does
  meanwhile is the disconnect rule below — the server can't tell a Leave
  from a dropped phone and doesn't need to. **Concede**
  (`POST /api/games/{id}/concede`, a confirm in the header) tells the
  engine (`concede`, `docs/engine.md`); the engine does the rest: the seat
  loses (its "X wants to concede" line reaches everyone through the
  engine record), a solo game ends with the AI as the winner (or "You
  lost" when several AIs play on), a table goes on without you. Smoked
  on the real engine 2026-09-17: concede at turn 2 of a CPU game ends it
  with the AI as winner in under a second. A concede at the very first
  question ("Select a starting player") or at a mulligan, before anyone
  has priority, is a loss too: the engine ends that game on the
  conceding thread and names the winner a moment later, and a result
  read in between used to say draw; the seat now reads a draw only once
  the game thread has settled it (`pin/2026-10-01a`,
  [#32](https://github.com/narfman0/fullpod/issues/32)). The
  question you may have been sitting on is answered with the
  `__concede__` marker (`decision.taken` "Concede" on the stream), so the
  seat loop stops waiting on a browser and asks the engine what happened.
  The route is for seated players; a watcher gets `403`.
- **A seat out at a table** (`seat_loop.seat_out`): before this, the
  first human to die ended the session for everyone (`player_dead` was
  game over). Now a dead or conceded seat with other humans still in is
  marked `seat.out` on the stream, and its loop turns into a watcher —
  `state` every 2 s, boards to that seat until the engine's game ends —
  so the session ends with the game. When the last person is out the
  session ends there, as before: an AI-only game plays to nobody, and the
  record says who lost. The engine drops the conceding seat's open
  question with the concede, so the next poll never hands it out again,
  and every result for that seat says `conceded: true`
  (`pin/2026-10-01a`).
- **Disconnect grace** (`FULLPOD_DISCONNECT_GRACE_S`, 90 s): at a table a
  dropped (or departed) seat's decisions get the safe default until it
  reconnects ("X is away — passing for them until they're back").
  **Solo games wait** instead (phones background the browser constantly;
  the AI only moves when you answer, so nothing is spent) and
  `FULLPOD_ABANDON_SOLO_S` (**10 min**) after the last socket closed are
  **parked** if resumable (`docs/save-resume.md`: processes stop, the
  record and the saved board stay, History shows Resume). The window was
  an hour until every game kept a saved board; a parked game costs
  nothing (no pilot, no engine seat) and comes back in a second from the
  board, so the owner set it to 10 minutes (owner decision, 2026-10-01,
  [#25](https://github.com/narfman0/fullpod/issues/25)). The clock runs
  only while no socket is open: a person sitting on a question with the
  board up is never parked. A solo game that can't be parked — one against
  XMage's CPU before the engine has saved its first board
  (`docs/save-resume.md` "Snapshots") — is **left waiting** rather than
  ended (owner decision, 2026-09-17: no clock against the computer);
  History keeps it live with Rejoin, and it lives until a dev restart or
  the owner aborts it. On Fly, `auto_stop_machines = "stop"` with
  `min_machines_running = 0` stops the machine within minutes of zero
  connections, and a game like this dies with it (seen 2026-09-16: phone
  slept, machine autostopped, phone woke into a fresh process; again
  2026-09-19, 38 turns in). So while any game is running the server
  holds a connection to its own public host through the proxy — the
  keepalive, `docs/deploy-fly.md` "Idle → $0" — and a dark phone no
  longer takes the box down with it. That is unchanged by the shorter
  window: the keepalive is still held while a game runs, so a phone gone
  dark keeps the box up for those 10 minutes and then the park lets it go
  (whether the keepalive is needed at all now is the owner's open call,
  #25).
- **Refusals carry a close code the browser can see**: the socket is
  accepted first and then closed with 4004 / 4401 / 4403. A close before
  accept is an HTTP 403 handshake rejection, which a browser reports as a
  bare 1006 — the client took that for a dropped network and retried a
  game the server no longer had, forever. The client also treats 4401 as
  final and, after two drops in a row, asks `GET /api/games/{id}` whether
  the game still exists before retrying more.
- **A socket is bounded** (#122): any signed-in account may watch any
  public game, so one account holds at most 12 game sockets across every
  game (`MAX_SOCKETS_PER_ACCOUNT`; a game in two tabs and a third watching
  is far under it) and is closed with 4429 past it — the client waits out
  its backoff and tries again, without asking after the game. The join
  page's table socket (`/ws/tables/{code}`) has a count of its own with the
  same cap (#126); past it the page polls the table instead. The join
  page sends nothing on it, but the server reads it all the same, so a
  closed tab's disconnect frees its slot at once rather than when the
  table next changes (#128); a send to a client that went between a
  table change and the send, and a read that fails rather than sees the
  close, end that socket quietly (#130). A join that replays more than a
  live tail of the record is a costly read at the read gate (#130,
  `share-replays.md` "What a read costs"): charged to the account,
  one at a time, encoded off the loop, and closed 4429 when refused —
  the client's backoff covers it like the socket cap. The board's own
  reconnect asks from its next seq with `sync=0`, a tail that is free.
  A frame over
  64 KiB (`WS_MAX_BYTES`) closes the socket with 1009: the largest message
  a client sends, a decision naming every attacker on a big board or a chat
  line of 500 four-byte characters, is about 2 KB. uvicorn runs with the
  same `--ws-max-size` and `--ws-max-queue 4` (the Dockerfile's CMD,
  `make server`), against its defaults of 16 MiB and 32 frames, which let
  one account take the server from 88 MB to over 800 MB in seconds.
- **Leaving ends the game on the engine too**: abort and pause send the
  engine `end_game`, which ends the game and frees its seats. (Before the
  one-JVM engine, an abandoned game's CPU players kept playing each other
  on the shared server and stalled a live game — report `f4c67e2c56`;
  the shape of the engine made that impossible rather than fixed.)
- **The engine's own messages reach the board**: "[System] …" lines the
  engine attaches to a seat's next result as `recent_chat` — "Couldn't
  pay {4}{G}: no mana source can pay it" when the auto-payer cancels a
  cast — are relayed to that seat as engine messages (`_relay_chat`).
  Before this a cast that died for mana vanished without a word (report
  `642a561a1a`).
- **Abandoned tables**: when every human seat has been gone for
  `FULLPOD_ABANDON_S` (600 s) the game is aborted ("Abandoned — everyone
  left the table") so a closed tab can't leave pilots spending.
- **Orphan sweep** (`sweep.py`) at startup kills stale engine JVMs
  (`SeatHost`) from a crashed server — only its own: the engine works in
  `$FULLPOD_HOME/engine/seat`, and a JVM working under another home is
  another server's on the same box (`multi-agent.md`). The same boot
  removes the five-JVM engine's leftovers from `$FULLPOD_HOME/engine`
  (`warm/`, `xmage-server.log`, `xvfb.log`, `server_config.xml`) by exact
  name, logging what it removed; `seat/` and `seat-host.log` are the live
  engine's and stay. It also removes `$FULLPOD_HOME/secret` when
  `FULLPOD_SECRET` is set, since nothing reads the file then
  (`production.md` step 2); without the variable the file is the key.
- Engine "Card not found" at seating fails the game in ~2 s with the card
  named (`decks.md`).

## A full box (2026-10-03, #55)

Every game lives in the one engine JVM, so they share its heap: a
four-player CPU game holds 170–340 MB live and a think up to ~150 MB more
(`engine.md` "Numbers") under `FULLPOD_JVM_HEAP_SEAT`, and running it out
ends every game on the box, not the one that asked. So the box counts:
`FULLPOD_MAX_GAMES` (default 3, sized from those numbers for the 1536m
heap; 0 = no cap) is the most games running at once, and a start past it
— `POST /api/games`, a resume, a table's start — is a 503 "Every table is
taken right now — try again in a few minutes". `Services.require_room`
is the one check, called with nothing awaited between it and the
registry's create/resume, so two starts can't both take the last place.
A refused table stays open; the same click works once a game ends.

- The owner is not exempt: the limit is the heap, not a permission.
- One person's share of the box is checked in the same place
  (`soft-launch-auth.md` "Games per person").
- `/api/status` carries `max_games` beside `games_running`; the lobby
  shows a pill while the box is full, before anyone clicks.
- A game that finished stays in the registry but does not count; a parked
  one has left it.
- The default against measurement (`engine.md` "Numbers under load",
  #56): four cores carry four four-player CPU games before the thinks
  start running to their cap, and the heap held at eight; 3 leaves room
  for Fly's slower shared CPUs.

## A stalled engine socket (2026-09-19)

Checked because a bridge-era report (`f4c67e2c56`) had a human seat never
restored after a stall — the bridge logged "Ping failed" and never
reconnected, while the spectator's own connection did. **Nothing
reconnects a seat here, and nothing has to:** the seats are objects
inside the one SeatHost JVM ("Always-hot engine"), and the product's only
engine connection is one loopback socket per game, shared by every seat
of that game (`SeatClient`). There is no per-seat connection to stall by
itself, so the state that report describes — one seat disconnected while
another is live — cannot arise. What the seat engine can do instead:

- **A long-poll that comes back empty** is the ordinary stall: the seat's
  `next_decision` waits `DECISION_WAIT_MS` (60 s) and the loop simply asks
  again, for as long as the game lives.
- **A game that goes quiet** for `FULLPOD_STUCK_S` while nobody is being
  asked gets one `error` on its stream from the ops loop
  (`_flag_stuck_games`), so the board and the health page say so.
- **The JVM exits** (an `OutOfMemoryError` exits it on purpose,
  `-XX:+ExitOnOutOfMemoryError`): the ops watchdog sees `server.exited`,
  parks every game (`app-health.md` "Engine watchdog") — "The game engine
  crashed and is restarting — nobody won; the game is paused where it
  stopped. Resume it from the lobby.", no `game.finished`, the saved board
  kept — and restarts it. A game whose driver already failed on the dead
  socket (below) gets the same line; one nothing could resume (a CPU game
  before its first saved board) ends with the reason instead of staying
  paused forever. Pinned by `test_health.py`
  "an_engine_crash_parks_every_game_instead_of_ending_it".
- **The socket dies under a live game**: every seat waiting on it is
  failed at once (`_read_loop` fails the pending futures with
  `ConnectionError`) and a call made *after* that fails immediately too,
  rather than waiting out its own 75 s timeout (`SeatClient._gone`, the
  one fix this check produced). The driver lets that out, `_run_driver`
  puts it on the stream as an `error` the board shows, and the watchdog
  above parks the game and restarts the engine — the game stops loudly
  instead of sitting there. Pinned by `test_seat_game.py`
  "a_dead_engine_socket_fails_the_waiting_seat_and_the_next_call_at_once"
  and "…surfaces_on_the_stream_as_an_error".
- **A reply the reader can't take** (2026-09-30, report `11da84c086`):
  the socket is alive but its reader raised. The one way seen is the line
  limit — a `next_decision` reply is one line carrying the whole board,
  and a 28-land Aftermath Analyst return with two landfall triggers per
  land built one over asyncio's default 64 KiB, so `readline` raised
  `ValueError` and the game was abandoned as "seat host connection
  closed" with the JVM running. The client's limit is now its own
  (`SeatClient.LINE_LIMIT`, 16 MiB; a snapshot of the same board is
  megabytes), a reader exception is logged (`engine.reader_failed`) and
  raised as "seat host reply could not be read (…)", and since the
  seats live on in the JVM the next call opens a new socket
  (`engine.reconnected`): a read that was waiting — `next_decision`,
  `state`, `ping` — is asked again on it, an answer is not (the host took
  it; its error reaches the loop, which asks again). Pinned by
  `test_seat_game.py` "a_reply_over_64_kib_is_read_whole" and
  "a_reply_the_reader_cannot_take_is_asked_again_on_a_new_socket".

- **The game thread dies** under a live game while the JVM and the
  socket live on, so none of the above fires. Report `fa5cec13dd` was an
  `OutOfMemoryError` in `GameState.copy`; since 2026-09-24 an
  out-of-heap exits the whole JVM (above), so this is any other error
  that ends the thread. The seat's reply says `engine_died` with the
  thread's cause (`engine.md` "The end of a game"); `check_engine_alive`
  raises `EngineGameDied` from the seat's `next_decision` (and a watching
  seat's `state`), and `_run_driver` puts one `error` on the stream,
  flagged `engine_died`: "The game engine crashed (game thread died:
  java.lang.OutOfMemoryError: Java heap space). Nobody won — the game is
  paused where it stopped; Resume it from the lobby." No `game.finished`
  is written, so the game is paused — resumable when its provenance
  allows (`save-resume.md`), from the saved board when it has one. It is
  never a result: before `pin/2026-09-24a` it was announced as "Winner:
  Game is a draw". Pinned by `test_seat_game.py`
  "a_dead_game_thread_is_a_crash_on_the_stream_not_a_draw".
- **Any other driver crash** puts one fixed `error` line on the stream
  (`game.DRIVER_CRASHED`: "The game stopped on an error. Nobody won; the
  details are in the server log.") and the exception goes to the log
  (`game.crashed` and its trace). Its text never reaches the stream: a
  public game's stream is read with no account, and an exception can
  carry what isn't public (`NotEnoughCredit` states the owner's
  shortfall, #128). Pinned by `test_spectate.py`
  "a_driver_crash_puts_a_fixed_line_on_the_stream_not_the_exception".

The player's own connection — the browser's socket, the one they would
call "reconnecting" — is "Connection honesty" below: it heartbeats,
reconnects, and picks a parked game back up.

## A promotion parks live games (2026-09-19)

A promotion replaces the one machine (`docs/deploy-fly.md`): Fly sends SIGINT
and the lifespan calls `registry.shutdown_all()`. It **parks** rather than
aborts, so a game survives a deploy at the cost of a minute.

- **The line comes before the park.** Each live game gets one
  `engine.message` on its own stream — "Server update in progress — the game
  picks up where it left off." or, when its provenance says it could never be
  resumed, "…this game ends here:" with the reason — and only then
  `pause(reason="Server restarting")`, which parks a resumable game (no
  `game.finished`) and ends the rest with the same reason
  (`docs/save-resume.md` phase 4). The sockets are usually closed by the host
  before any of this is written, which is exactly why it is on the stream:
  the board reads it out of the record when it reconnects. The games are
  parked together rather than one after another, so a table's worth of them
  fits in the 20 s bound (Fly's `kill_timeout` is 60 s), and each is
  uploaded to the bucket the moment it is parked, inside the same bound
  (`park_all(store=True)`, `docs/production.md` step 6): the copy the next
  machine resumes from if this one's disk does not come back. One the
  bound cuts short is parked here all the same and the ops loop uploads it
  after the boot. Only *live* games
  hear it: the registry also holds every game that finished or crashed since
  the box booted (only `abort` and `pause` drop one), and a closed record is
  left exactly as it ended — a line after its `game.finished` would be a lie
  Replay would then print.
- **The board picks itself up.** A socket the server won't hold — close 4004,
  or a second bare drop in a row — makes the client ask
  `GET /api/games/{id}` what became of the game (`api.ts` `gameStanding`).
  Paused and resumable: it posts `resume` itself and reconnects, and the
  replay's own progress lines ("Replaying decisions… n/N") take over the
  waiting bar. Already running: another seat resumed it first and this is a
  rejoin — the route's 409 needs no reading, because the standing already
  said "running". A game whose directory is not on the new machine is
  fetched from the bucket by the resume (`game_dir`) and resumed exactly
  as from the local disk. Not resumable, or gone: the existing "The server no longer
  has this game — Back to lobby" board, with the reason the resume model
  gives. It keeps asking through the box's restart and the engine's boot
  (~45–90 s there) instead of giving up, and says which of those it is
  waiting for (`recovering`, under the table). The resume route holds each of
  those polls for the engine exactly as a game start does (`await_engine`), so
  a warming box answers 200 when the boot finishes and only a box whose engine
  is genuinely down answers 503 with the reason — the boot is never a 500 the
  logs and the `docs/app-health.md` counters read as a fault. Running and
  resumable are asked again on the far side of that wait, so when both seats
  of a table poll through one boot the second one gets the rejoin 409 rather
  than starting a second game over the first.
- **The promotion looks first.** `deploy-dev.yml` reads
  `/api/status.games_running`, `games_pin_bound` and `version.engine_pin`
  before deploying (`docs/deploy-fly.md` §10).

Known limits, all of them the resume model's (`docs/save-resume.md`):

- **An engine promotion replays what it can and ends the rest**
  (2026-10-01, [#21](https://github.com/narfman0/fullpod/issues/21)). The
  saved board only loads on the pin that wrote it, so across a pin a game
  comes back by replaying its record, which checks itself and parks
  `diverged` if the new engine plays it differently (`docs/save-resume.md`
  "Across an engine pin"). A game whose board is its only route — an
  XMage-AI seat, or one already resumed from a board — ends
  (`engine_changed`), and the deploy waits for those
  (`games_pin_bound`). The outgoing process can't know whether the next
  one moves the pin, so such a game's line says it picks up where it left
  off "unless the update changes the game engine: then it ends here"
  (`SHUTDOWN_PARKED_PIN_BOUND`); a replayable game gets the plain line,
  true either way.
- **Every game resumes from the saved board** (`docs/save-resume.md`
  "Snapshots", "Every game"): the engine keeps the whole game on disk at
  a top-level question, so a promotion's park finds it there and says
  which (`game.parked.saved`: seq, turn, size); the park itself writes
  nothing. A game with no board yet (none of its questions stayed open
  long enough to be written) replays its record instead; a free-practice
  game without one can't (XMage's AI moves are not query events) and is
  ended (`cpu_seat`).
- **A replay that diverges parks the game read-only**, as it does anywhere
  else: `game.resume_failed`, reason `diverged`, and the engine's
  `replay_status.json` names the seq and the two log lines.

## A running game checkpoints every turn (2026-10-06, #73)

A crash parks nothing — an out-of-memory kill of uvicorn, a host that
fails — so on a disk that does not come back the bucket's copy is all there
is. At each turn line (`— Turn N (name) —`) the registry checkpoints the
game (`GameRegistry.checkpoint_soon` → `GameArchive.checkpoint`): the saved
board, the engine record and the stream, whichever changed, in a task of
its own on the archive's own threads, so the game's task and its stream
never wait on the bucket. One runs per game at a time; turn lines that
arrive meanwhile make one more after it, for the newest. Each checkpoint
also rewrites the game's index row from its stream (turns, saved board),
so after a crash the boot backfill turns the row `parked` with the summary
of the copy, History offers Resume, and the resume fetches that copy and
starts from it — the board from turn N−1's last top-level question, at
most the turn in progress lost. What it costs and how a copy is stored:
`docs/production.md` step 6.

## Connection honesty (client)

The badge shows the real state — "● live / ↻ reconnecting… / ○ offline"
with tooltips — not the raw websocket state. A 15 s heartbeat catches
silently dead mobile sockets; returning to the tab reconnects at once;
a server that no longer has the game (close code 4004) shows "The server
no longer has this game — Back to lobby" instead of retrying forever.
Rejoin / resume-on-reload work through the same path.
