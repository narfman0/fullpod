# A `/promote` skill that gathers changelog raw material and calls the CLI

`fullpod_server/changelog.py` (`docs/changelog.md`) is built: `draft
--fixes FILE --notes FILE` writes one Haiku-authored entry from curated
lines, `GET /api/changelog` serves it, the lobby shows a "what's new" pip.
What's still manual is the gathering step — picking which commits and
which fixes are worth a line — and the promotion sequencing around it.

## The skill

`.claude/skills/promote/SKILL.md` (this repo has no `skills/` directory
yet — first one). Directs; never writes changelog prose itself
(`AGENTS.md`'s CLI-tools-not-improvised-calls rule):

1. `git log origin/deploy/dev..HEAD --oneline` for the commit range since
   the last promotion — pick the user-facing ones by hand (skip
   refactors/docs/test-only/internal), one line each → `--notes`.
2. Closed reports since the last promotion as `--fixes` —
   `todo/report-queue-cli-and-skill.md` lands `reports list --state
   closed` as the source; until then, whatever the owner names.
3. Trim to 30 lines combined if over (drop lowest-value `--notes` first).
4. `uv run python -m fullpod_server.changelog draft --fixes fixes.txt
   --notes notes.txt` (from `server/`); show the owner the drafted entry.
5. Owner approves (or edits `CHANGELOG.md` directly — it's plain
   markdown) → commit → *then* `git push origin main:deploy/dev`
   (`docs/deploy-fly.md` §7, already documents this manual sequence).

Blocked on `todo/report-queue-cli-and-skill.md` for step 2's real source;
can land without it (step 2 falls back to owner-named fixes) but is more
useful after.

Once built, fold it into `docs/deploy-fly.md` §7 in place of the current
by-hand `changelog draft` line, and this file goes away.
