---
name: next
description: What to work on next — the open GitHub issues and the new problem reports on every deployed box, in one list. Use when the owner asks "what's next", "what's the next task", "what should I work on", "anything in the queue", or wants to pick up feedback.
---

# What's next

Two sources, merged into one list for the owner to pick from. Never
start work from this list on your own: the owner assigns (AGENTS.md).

## 1. The backlog: the open issues

```
gh issue list --limit 100
```

One title per issue is the whole overview; `--label triage` is what the
daily triage run filed and the owner has not read yet. Read an issue's
body (`gh issue view <n>`) only when the owner picks it.

## 2. The queues: new reports on each box

One `status` and one `reports list` per source, through the CLI (never
`curl`):

```
cd server && uv run python -m fullpod_server.client --base <base> status
cd server && uv run python -m fullpod_server.client --base <base> reports list
```

`status` needs no sign-in and prints one line — engine, games running,
build, engine pin, card-data date, flags — so a box that is down, stale or
busy is visible before its queue is read.

| source | base | sign-in |
|---|---|---|
| fullpod-dev | `https://fullpod-dev.fly.dev` | `FULLPOD_TOKEN` (an owner access token, in `.env`) |

Add prod as a second row when it exists; nothing else changes.

`reports list` prints `id  state  category  reporter  "note"`, oldest
first. For any report the owner is curious about, `reports show <id>
--out /tmp/<id>.json` and read the file (the capture is long: events
window, pending decision, provenance, console).

## 3. Present

One list, backlog first, then each source's `status` line and its reports
under its name, then
anything already `in_progress` you found (`reports list --state
in_progress`) so it isn't picked twice. Nothing else — no ranking, no
diagnosis; one line each.

## When the owner picks a report

That is when a report becomes a task, not before:

1. `gh issue create --label feedback --label <the report's category>` —
   the title is the task in one line; the body quotes the report id and
   the reporter's words, and calls them "the reporter": their name,
   handle and email stay on the box (`AGENTS.md` "Open work"). The issue
   is the diagnosis.
2. `reports take <id> --issue <n>` (it reads the issue's title and URL
   from `gh` and moves the report to in progress).
3. The finishing commit closes the issue (`Closes #<n>`); then
   `reports done <id> --sha <sha> --what "<one sentence for the reporter>"`.
4. Once the owner has promoted `deploy/dev` (or the reporter confirmed):
   `reports close <id>` — it refuses while the sha isn't on the box.

Not doing it: `reports close <id> --what "<why>"` — the reporter reads
that line.
