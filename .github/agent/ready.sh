#!/usr/bin/env bash
# Put an approved agent fix on today's `main` and run the checks on it
# (agent-run.yml, the `recheck` job). Always: the gate ran in the fixer's own
# job, where the fixer's code could have written its result, so this is the
# one run of the checks no agent touched (#129).
# Runs the fix's code (`make check`), so its job holds the read-only token
# only, and its result can only stop a landing, never start one: `finish`
# lands the commit the review job approved, rebasing it itself (land.sh).
# Exits non-zero, with the reason in .agent/land.log, when the fix no
# longer fits `main`.
#
#   ready.sh <issue> <bundles> <approved head>
set -euo pipefail
N="$1" B="$2" HEAD_SHA="$3"
mkdir -p .agent
git fetch -q --no-tags "$B/product.bundle" "refs/heads/agent/issue-$N:refs/heads/agent/issue-$N"
[ "$(git rev-parse "refs/heads/agent/issue-$N")" = "$HEAD_SHA" ] || {
  echo "::error::the bundle is not the commit the review approved ($HEAD_SHA)" | tee .agent/land.log
  exit 1
}
git switch -q "agent/issue-$N"
# LAND_ORIGIN replaces the GitHub URL (test_workflows.py), as in land.sh.
git fetch -q "${LAND_ORIGIN:-https://x-access-token:${GH_TOKEN:-}@github.com/${GITHUB_REPOSITORY:-}.git}" main
unset GH_TOKEN || true
if ! git merge-base --is-ancestor FETCH_HEAD HEAD; then
  git rebase -q FETCH_HEAD || {
    git rebase --abort
    echo "::error::rebasing onto main conflicts; the fix needs the owner" | tee .agent/land.log
    exit 1
  }
fi
make check >.agent/land-check.log 2>&1 || {
  echo "::error::make check fails on the fix on today's main (.agent/land-check.log)" | tee .agent/land.log
  tail -40 .agent/land-check.log
  exit 1
}
