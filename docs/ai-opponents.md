# AI opponents — design (as built, 2026-09-17)

How an AI seat gets a deck, a plan, a name and a brain. Server code:
`deck_gen.py`, `gameplan.py`, `precons.py`, `models.py` (the create body), the driver in
`xmage_game.py` (seats in `seats.py`); the pilot is `pilot.py`.

## Principles

- The engine enumerates legal options; the pilot only chooses among them.
  Invalid output → one reprompt with the legal list → safe default (pass /
  no blocks). Invalid-action rate is a tracked metric.
- Pilots are Haiku (`claude-haiku-4-5`). Play strength is not the current
  goal; the product loop is. Quality is spent where it is one-time and
  cached: decks are drafted by Opus (`FULLPOD_DRAFT_MODEL`), gameplans by
  Sonnet (`FULLPOD_GAMEPLAN_MODEL`). "Haiku shouldn't build decks."
- Everything expensive is cached by content hash and versioned so old
  artefacts regenerate lazily when the generator improves.

## Pilot types per seat

The New game wizard (and table host controls) pick a pilot per AI seat:

- **LLM** — `pilot.py` (the `pilot` tier: Haiku; `llm-providers.md`)
  with the deck's gameplan in its cached system prompt: the seat is a `SeatPlayer` in the engine and the model
  picks among `options_for(result)` — the same list a person is shown —
  with routine windows passed without a call (empty windows, Arena-style
  stops, mulligans by land count, the starting player, trigger order, and
  any yes/no the model has already said to answer "always" — its own map,
  keyed as the engine keys one, `board-ui.md` "Remembered answers"),
  one reprompt on an illegal answer, then the safe default; errors and a
  reached budget put the seat on autopilot, loudly. Its reasons stream as
  `ai.thought`; usage goes to the ledger per call, and the seat's own
  `<user>_llm.jsonl` in the game dir records each call and each answered
  question with both clocks — the model round trip and what the engine
  waited for (`app-health.md` "The pilot log").
- **XMage AI (free)** — a `ComputerPlayer7` seat in the engine with the
  chosen deck: no gameplan, pilot or ledger entry. API:
  `opponents[].cpu: true`, and it is the default for any seat that doesn't
  say otherwise (LLM pilots are opt-in per seat); lobby "Free practice" =
  random precon vs a CPU seat. Mixed tables (LLM + CPU) work. The CPU's choices are engine-side
  (no callback), so they show as log actions, not `decision.taken` — and
  can't be replayed, so such a game pauses and resumes from the engine's
  saved board instead (`save-resume.md` "Snapshots"); at that resume the
  CPU's seat can be handed to an LLM pilot (`POST …/resume?opponent=llm`).

Without an LLM provider key every opponent is coerced to the CPU pilot
(`models.OpponentIn`) — see `game-runtime.md` § Features.

## Gameplans

`gameplan.py`: one call per decklist (the `gameplan` tier: Sonnet; cached in the gameplans
store by decklist hash, scoped by `GAMEPLAN_VERSION`, currently 3; a golden
deck instead carries the plan a person reviewed, and generates nothing)
produces a ~900-word plan with fixed sections: identity, win conditions,
key pieces, mulligan guide, sequencing by turn, tutor targets,
interaction, don'ts. Accuracy rules: cite only listed cards, never claim a
combo unless every piece is listed and the printed text supports it,
prefer fewer correct instructions. The driver appends the plan to the
pilot's default prompt as `--system-prompt`, so it sits in the prompt-cache
prefix; an `ai.gameplan` event carries it in the stream. Generation
failure is an `error` event and the game plays on. `make gameplans`
pre-warms all precons; generated decks get theirs at creation.

## Generated decks by bracket

`deck_gen.py` + `GET /api/ai-decks`:

1. Commander: given, or a random popular legend.
2. Candidate pool: colour identity, bracket rules, XMage-implemented cards
   only (93 of the top 6k EDHREC cards are not in the engine).
3. Draft: the model picks 63 nonland + utility lands from the pool.
4. Assemble (server, deterministic): drop hallucinated names, enforce the
   game-changer budget (GC lands like Ancient Tomb count), enforce the
   tutor cap (bracket 1: one, bracket 2: three), keep non-GC fast mana
   (Mana Vault, Moxen, rituals, Ancient Tomb…) out of brackets 1–2, fill
   by popularity, basics by pip weight.
5. Validate, estimate the bracket, generate the gameplan, persist
   (`AIDeckStore`; record = name, commander, bracket, archetype, colours,
   model, estimate, cards, `.dck`, gameplan hash).

Generation left the product on 2026-09-16 (`golden-decks.md`): the panel,
the on-the-fly draft and `POST /api/ai-decks` are gone; `DELETE
/api/ai-decks/{id}` and the lobby × that called it followed on 2026-09-20,
because nothing should remove a deck everybody is served from a browse list.
What is left is read-only, and `deck_gen` is the authoring CLI that writes a
candidate into `server/data/golden` for review. An AI seat's `{bracket}`
serves a golden deck first and then one of these, and an empty bracket is an
error rather than a two-minute draft. The decks generated before the decision are still
listed, still playable, and still the fallback until the golden registry
fills.

Known limits: bracket 5 is "bracket 4 with more game changers" (real cEDH
needs combo knowledge); bracket 3 drafts skew "stapley" (top-200 EDHREC
down-weighting is open). A stored bracket estimate is no longer one of
them: it carries the rules' version and a deck is re-estimated on load when
the rules have moved on (`docs/decks.md` "Bracket estimate").

## Precons

All 139 bundled Commander precons (`server/data/precons`, written by
`precon_sync` from MTGJSON — `decks.md` "Precons") are listed with their
commander(s) on `SB:` lines, so a precon seat's command zone is filled
by the file itself; the store no longer infers anything.

## Names

Engine usernames are per game and unique (`AI1-<gid>`, `You-<gid>`…);
two concurrent logins with the same name kick each other off the shared
engine. Users never see them: `game.created` carries `seat_labels` and a
`display` map, and `EventStream.rewrite` (`make_prettifier`) replaces
engine usernames in every string of every event (log lines, decision
messages/options/refs, board player names, results) before it is stored —
only the `display` / `seat_people` maps keep the raw names. An AI seat is
labelled by its commander (else deck name), CPU seats get "(CPU)". Test
oracle: a whole game's stream contains no `-[0-9a-f]{4}` suffix outside
`display`.

## Pilot error visibility

The pilot's error path is "pass priority", so a broken pilot looks like a
passive player. Root cause of the 2026-09-14 "AI never plays" incident: the
native Anthropic adapter put `cache_control` inside `tool_result.content`,
the API returned 400 on every call, and the AI passed all game. Fixed in
the fork (marker on the `tool_result` block; regression test). Decision:
pilot `llm_error` events are surfaced in the game log (first failure, then
every 10th) and `permanent_llm_failure` / `auto_pilot_mode` are always
shown, so silent passing cannot masquerade as bad play. Measured after the
fix: 93 calls, 0 errors, 84/93 prompt-cache hits.
