# The backlog is GitHub issues, so a triage run files one and nothing has to open a pull request

Proposal (owner asked 2026-09-29). Nothing here is built yet.

## Why

The daily triage routine's only way to write down a verdict is a file in
this repo, so every report it takes becomes a branch and a pull request
the owner has to notice and merge. Three of them came and went unseen
(`docs/app-health.md` "Being told" — GitHub notifies nobody of their own
action), and the fix for *being told* was a notice by mail; the PR itself
is still there, and it is pure ceremony: the change is one paragraph of
prose that no reviewer gates and no CI can check.

An issue is that paragraph with no commit, no branch and no merge. It
keeps everything one-file-per-task was for — two agents never conflict on
the backlog, one item is one thing you hand to one agent, the first line
is the overview — and drops the only part that costs anything.

This reverses decision 4 in `docs/multi-agent.md` (2026-09-17: "GitHub
issues and beads were considered and declined: nothing external, nothing
to install"), on a reason that did not exist then — a scheduled agent
writing to the backlog every morning. `gh` is already how this repo talks
to GitHub (CI, the engine-refresh rehearsal, the triage PR itself), so
nothing new is installed. The repository is private, so a player's words
filed as an issue stay exactly as private as the report they came from.

## What the backlog becomes

- **One issue is one thing you would hand to one agent.** The `#`
  one-liner is the title; today's file body is the issue body. No index —
  `gh issue list` is the index, the way the directory listing was.
- **The owner assigns** (in the prompt), as today. GitHub's assignee
  field stays unused; there is still no claim field.
- **Done means the issue is closed**, by the finishing commit: `Closes
  #N` in the message closes it when the commit reaches `main`. Same
  discipline as deleting the file, one less thing to remember. Anything
  worth keeping still becomes a `docs/` record first.
- **Proposals and investigations are issues too** — a new idea is a new
  issue, never an edit to someone else's.
- **Splitting is cheap**: cut the part being handed out into its own
  issue and link it.

## The labels — the whole vocabulary

| label | means |
|---|---|
| `feedback` | born from a report on a box; the body quotes the report id and the reporter's words |
| `triage` | filed by the daily routine and not yet read by the owner; the owner drops the label when they read it |
| `rules` `ui` `opponent` `stuck` `idea` | the report's own category, the same five words the report sheet offers, so there is one vocabulary end to end |
| `engine` | the serial lane (`docs/multi-agent.md`): one engine issue at a time, its own `engine/mage` clone |

Nothing else. GitHub's stock labels (`bug`, `enhancement`, `good first
issue`, …) are deleted, so the label list *is* the vocabulary and no
agent has to guess which of two words to use.

`triage` is the issue-side counterpart of the `Triaged <date>:` note the
routine leaves on a report: the note keeps the routine from
re-diagnosing, the label tells the owner which issues arrived while they
slept.

## The move — one script, one commit

1. **Labels**: `gh label create` for the eight above (idempotent),
   `gh label delete` for the stock ones.
2. **The 23 open files** → issues: title is `head -1`, body is the rest
   plus a provenance line (`From todo/<slug>.md, <sha>`), labelled
   `engine` where the file names that lane and `feedback` + its category
   where it quotes a report id. The script prints the slug → number map
   and is a one-off in a scratch dir, not committed.
3. **One commit** deletes `todo/` and rewrites every rule and reference
   with that map:
   - `AGENTS.md` — the "Open work" section becomes the above; the
     parallel-work bullet about the backlog; a new decision in force
     dated 2026-09-29.
   - `docs/multi-agent.md` — decisions 3 and 4 rewritten with the reason
     this changed, so the record says why it was declined and why it is
     not any more.
   - `README.md` (the repo map), `docs/README.md`, `docs/roadmap.md`.
   - `docs/app-health.md` — "Working it" (`reports take`), "Being told"
     (what the routine does instead of a PR).
   - `.agents/skills/next/SKILL.md` — §1 becomes `gh issue list
     --json number,title,labels`; "when the owner picks a report"
     becomes `gh issue create`.
   - the ~20 `todo/<slug>.md` cross-references inside `docs/` (board-ui,
     engine, engine-fork, engine-ui-surface, game-runtime, ai-opponents,
     decks, save-resume, golden-decks) and the comment in
     `.github/workflows/browser-checks.yml`, each to `#N`.
4. **`client.py reports take --issue N`** replaces `--todo PATH`. The
   note stays a template (`TAKE_NOTE`), and the CLI reads the title and
   URL itself (`gh issue view N --json title,url`) rather than letting a
   caller compose them — the same reason `todo_title()` reads the file
   today (AGENTS.md: maintenance is CLI tools). `--todo` goes; nothing
   outside this repo calls it. `tests/test_client_reports.py` stubs the
   `gh` call.
5. **The triage routine** (cloud routine, `docs/app-health.md` "Being
   told") stops branching: `gh issue create --label triage,feedback,<category>`,
   then `reports take --issue N`, then the same `notify` — with issue
   links where the PR link was. Its prompt is edited in the cloud, not
   here; this task is done when the next run files an issue and opens no
   PR.

## What it costs

- The backlog leaves the working tree: no listing offline, and any agent
  that reads or writes it needs `gh` authenticated (the triage routine
  already holds the token it opens PRs with).
- Numbers are not slugs. A doc read at an old commit will point at a
  closed issue instead of a deleted file — no worse than today, but the
  cross-references stop being greppable by name.
- Nothing is backfilled: the todo files already deleted stay only in git
  history.
- A wave of parallel work is picked by issue number instead of by
  filename; nothing else about the worktree discipline changes.

## Alternative considered

**Hybrid** — feedback in issues, the owner's own backlog stays in
`todo/`. It buys the offline listing and costs two lists that the `next`
skill has to merge and two rules for the same thing, with the boundary
("is this feedback or backlog?") decided per item. Recommended against.
