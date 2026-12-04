---
name: promote
description: Promote main to fullpod-dev — gather what this batch ships, draft the changelog entry with the CLI, commit it, and (on the owner's word "promote") push deploy/dev and watch the deploy. Use when the owner says "promote", "ship to dev", "deploy dev", "patch notes", or asks what would go in the next changelog entry.
---

# Promote to `fullpod-dev`

Gather → draft → commit → push → watch. This skill only says *when to
run which command*: the changelog prose is written by the model inside
`changelog draft` from lines you curate, and every call to a box is a
`client.py` subcommand (AGENTS.md: maintenance is CLI tools, never curl).

**The push needs the word.** You push `deploy/dev` only when the owner's
own message for this task says "promote" (AGENTS.md, owner decision
2026-10-01). Routine batches no longer wait for it: `ship.yml` promotes
them itself after a risk review (AGENTS.md, 2026-12-04;
`docs/multi-agent.md` "Shipping"), so by hand the word is for a batch it
held, or for shipping sooner. "Ship to dev", "deploy", "patch notes" or a question about
the next entry is not the word: run §1–4 and stop at the drafted entry,
saying that "promote" is what makes you push. The word covers one
promotion; the next one needs it again.

Never write the entry by hand into `CHANGELOG.md` — `draft` writes it.

Work in your own worktree (AGENTS.md), never the owner's main checkout.

Scratch files (`fixes.txt`, `notes.txt`) go in a temp dir, never the repo.

## 1. The range

```
git fetch origin
git log origin/deploy/dev..origin/main --oneline
cd server && uv run python -m fullpod_server.client --base <base> status
```

`status` says what is live on the box; the deploy workflow waits for live
games itself (`docs/deploy-fly.md` §10), but say what you saw.

The log is everything this promotion would ship. Pick the user-facing
commits by hand — skip refactors, docs, tests, CI and internal plumbing —
and write one plain line each, what a player would notice, into
`notes.txt`. Say what changed, not which module.

## 2. The fixes

A report fixed in this batch was recorded with `reports done --sha`, so it
is in progress and labelled `fixed-on-main` (`docs/app-health.md`); it is
closed only *after* a promotion carries it. One call per box:

```
cd server && uv run python -m fullpod_server.client --base <base> reports list --state in_progress --json
```

(Sign-in as everywhere else: `FULLPOD_TOKEN` from `.env`. Boxes and
bases: the `next` skill.)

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

It prepends the entry to `CHANGELOG.md` and prints it; it commits
nothing. `draft` needs a model key (`.env`). If the model left out a line
worth keeping, say which.

Without the word, stop here: show the printed entry and say that
"promote" makes you commit and push it.

## 5. Commit and push

With the word: first one message to the owner — the printed entry, what
the box has live, and "pushing `main:deploy/dev` now" — then, in your
worktree, rebased on `origin/main`:

```
git add CHANGELOG.md && git commit -m "changelog: <date> promotion (<sha>)"
git push origin HEAD:main
git push origin HEAD:deploy/dev
```

Pushing `deploy/dev` runs CI and deploys (`docs/deploy-fly.md` §7); the
entry the box serves is then the one for what is running on it. Watch
the run (`gh run list --branch deploy/dev`, `gh run watch <id>`) and,
once it is green, read `status` again: the box should report the new
build and engine pin. A failed or held deploy is reported as it is, with
the failing step.

## 6. Afterwards

Once the box reports the promoted sha, the §2 reports can be closed —
`reports close <id>`, which refuses while the fix is not on the box. That
end of the loop is the `next` skill.
