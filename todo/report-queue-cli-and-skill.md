# The report queue as a CLI (`client.py reports …`) and a `/queue` skill that only calls it

The queue API is documented (`docs/app-health.md` "The report queue") but
the consumer is nothing: every pass so far (`2ea6d84`, and reports
`009462e808` / `94e936c39e` on 2026-09-18) was an agent hand-rolling
`curl` with a cookie jar, so note wording, labels and when to move state
differed per session. AGENTS.md now says maintenance is CLI tools; this
is the first one.

## The tool: a `reports` subcommand group on `fullpod_server.client`

`client.py` already has the sign-in story (`--email` / `--token` /
`FULLPOD_TOKEN` / the local owner cookie) and `--base`; reuse it. All
output is one line per item or JSON, nothing decorative, so an agent can
read it and a human can grep it.

- `reports list [--state new|in_progress|closed]` (default `new`) — oldest
  first: `id  state  category  reporter  "note"`; `--json` for the rows.
- `reports show <id> [--out FILE]` — the full capture (`GET
  /api/admin/reports/{id}`): as JSON to stdout, or written to FILE and
  the path printed (the events window is long; an agent Reads the file).
- `reports take <id> --todo todo/<slug>.md [--label …]` — `in_progress`,
  the category as a label, and the note **from the template**
  `Taking this as: <first line of the todo file>. (<todo path>)`.
- `reports done <id> --sha <sha> --what "…"` — `external_ref` = sha,
  label `fixed-on-main`, note `Done on main in <sha>: <what>. Reaches
  fullpod-dev with the next deploy.`
- `reports close <id> [--what "…"]` — `closed` (the reporter's email goes
  out with every note under "What was done"); refuses unless
  `external_ref` is on the box (`/api/status.version.sha` starts with it)
  or `--verified` says the reporter confirmed, so a report is never
  closed on a fix nobody can try.
- `reports note <id> "…"` — a free note, for the case the templates
  don't cover.

Templates are constants in the script with tests
(`server/tests/test_client_reports.py` or beside the existing client
tests): the note text for each verb, the `close` refusal, `list`
ordering. Server-side nothing changes; if a verb needs something the API
lacks, that is its own todo.

## The skill: `.claude/skills/queue/SKILL.md` (`/queue`)

The procedure, and only the procedure — it calls the tool, never
composes API calls:

1. `reports list` → for each new report, read `reports show`.
2. A bug or an idea worth doing → a `todo/<slug>.md` that quotes the
   report id and the reporter's words (the file is the diagnosis), then
   `reports take`. Not doing it → `reports close --what "<why>"`.
3. The task's finishing commit (the one that deletes the todo file) →
   `reports done --sha <that sha> --what "<one sentence for the
   reporter>"`.
4. After the owner promotes `deploy/dev` (or the reporter verifies) →
   `reports close`.

Record the result in `docs/app-health.md` (the queue section gets a
"Working it" paragraph naming the verbs and the templates) and delete
this file.
