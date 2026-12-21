#!/usr/bin/env bash
# Put an approved agent fix on today's `main` (agent-run.yml, the `work`
# job): rebase onto it and, when `main` moved since the gate, run `make
# check` again. Runs where the agents ran, so it has the read-only token
# only, and only for the fetch; landing is `finish`'s (land.sh). Run from a
# copy taken before the agent ran. Exits non-zero, with the reason in
# .agent/land.log, when the fix no longer fits `main`.
set -euo pipefail
mkdir -p .agent

# Uncommitted leftovers never land (.agent/ is ignored, so it stays).
git stash -q --include-untracked || true

git fetch -q "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" main
unset GH_TOKEN
if ! git merge-base --is-ancestor FETCH_HEAD HEAD; then
  git rebase -q FETCH_HEAD || {
    git rebase --abort
    echo "::error::rebasing onto main conflicts; the fix needs the owner" | tee .agent/land.log
    exit 1
  }
  make check >.agent/land-check.log 2>&1 || {
    echo "::error::make check fails after rebasing onto main (.agent/land-check.log)" | tee .agent/land.log
    tail -40 .agent/land-check.log
    exit 1
  }
fi
# The bundle's base: what `finish` already has.
git update-ref refs/remotes/origin/main FETCH_HEAD
