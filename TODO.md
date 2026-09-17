# Full Pod — open work

Open work is one file per task in `todo/` (decided 2026-09-17, user;
`docs/multi-agent.md` says why). This file holds only the decisions every
task must respect and the rules for the directory. What is built and why
lives in `docs/` (index: `docs/README.md`); nothing here restates it.

## Decisions in force

- **No prod deploy yet** (user decision, 2026-09-15): many days of testing
  on `fullpod-dev` first. B1–B6 in `docs/roadmap.md` stay parked; nothing
  in `todo/` should assume a public host.
- Haiku pilots only; Opus drafts decks, Sonnet writes gameplans
  (`CLAUDE.md`).
- **Deck generation is not a player-facing feature** (user decision,
  2026-09-16): decks reach a game only via the registry; `deck_gen` is a
  local authoring CLI whose output is reviewed and committed
  (`todo/golden-decks-authoring-pipeline.md`).
- **Triage is a separate consumer of the report queue** (user decision,
  2026-09-16): the app never triages, diagnoses, branches or deploys
  (`todo/feedback-queue-consumer.md`).

## The `todo/` directory

- **One file is one thing you would hand to one agent.** Kebab-case slug,
  no numbers, no dates in the name; the first line is a `#` one-liner, so
  `head -1 todo/*.md` is the overview. There is no index file — the
  listing is the index, and an index would be the one file every change
  touches again.
- **The owner assigns work** (in the prompt), so there is no claim field.
  An agent works only the file it was given, in its own worktree.
- **Done means the file is gone**, deleted in the same commit as the
  change. Anything worth keeping becomes a `docs/` record; there is no
  DONE section anywhere.
- **Proposals and investigations are files too**: a new idea is a new
  file, written and landed like any other change, never an edit to
  someone else's task.
- **Splitting is cheap**: when part of a file is handed out, cut that part
  into its own file first.
