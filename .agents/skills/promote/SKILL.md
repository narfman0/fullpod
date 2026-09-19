---
name: promote
description: Promote main to fullpod-dev — gather what this batch ships, draft the changelog entry with the CLI, and hand the owner the push. Use when the owner says "promote", "ship to dev", "deploy dev", "patch notes", or asks what would go in the next changelog entry.
---

# Promote to `fullpod-dev`

Gather → draft → review → the owner pushes. This skill only says *when to
run which command*: the changelog prose is written by the model inside
`changelog draft` from lines you curate, and every call to a box is a
`client.py` subcommand (AGENTS.md: maintenance is CLI tools, never curl).

Two things you never do yourself: write the entry by hand into
`CHANGELOG.md`, and push `deploy/dev` — that branch is the owner's
(AGENTS.md). You stop at a drafted entry the owner can read.

Scratch files (`fixes.txt`, `notes.txt`) go in a temp dir, never the repo.

## 1. The range

```
git fetch origin
git log origin/deploy/dev..origin/main --oneline
```

That is everything this promotion would ship. Pick the user-facing
commits by hand — skip refactors, docs, tests, CI and internal plumbing —
and write one plain line each, what a player would notice, into
`notes.txt`. Say what changed, not which module.

## 2. The fixes

A report fixed in this batch was recorded with `reports done --sha`, so it
is in progress and labelled `fixed-on-main` (`docs/app-health.md`); it is
closed only *after* a promotion carries it. One call per box:

```
cd server && uv run python -m fullpod_server.client --base <base> --email "$FULLPOD_OWNER_EMAIL" reports list --state in_progress --json
```

(Sign-in as everywhere else: `--email` while `open_signin` is on,
otherwise `FULLPOD_TOKEN`. Boxes and bases: the `next` skill.)

Keep the records whose `labels` hold `fixed-on-main` and whose
`external_ref` is in §1's range — `git merge-base --is-ancestor <ref>
origin/main` says yes and `… <ref> origin/deploy/dev` says no. Each one is
a line in `fixes.txt`, in the reporter's terms (what works now), not the
commit's. `reports list --state closed --json` is worth a glance for
anything closed `--verified` since the last promotion; a fix the box
already had is not news. No queue to read (no box, no reports) → the
fixes are whatever the owner names.

## 3. Trim

30 lines combined is the cap and `draft` refuses over it. Drop the
lowest-value `notes.txt` lines first; fixes are what reporters are
waiting to read.

## 4. Draft

```
cd server && uv run python -m fullpod_server.changelog draft --fixes <dir>/fixes.txt --notes <dir>/notes.txt
```

It prepends the entry to `CHANGELOG.md` and prints it. Show the owner the
printed entry. It commits nothing.

## 5. Hand it over

The owner approves, or edits `CHANGELOG.md` directly — it is plain
markdown. Then the two commands that are theirs, given as text:

```
git add CHANGELOG.md && git commit -m "changelog: <date> promotion (<sha>)"
git push origin main:deploy/dev
```

Pushing runs CI and deploys (`docs/deploy-fly.md` §7); the entry the box
serves is then the one for what is running on it.

## 6. Afterwards

Once the box reports the promoted sha, the §2 reports can be closed —
`reports close <id>`, which refuses while the fix is not on the box. That
end of the loop is the `next` skill.
