#!/usr/bin/env bash
# What engine-upstream.yml's `resolve` job checks after the resolver: in the
# fork's clone (run from mage/), the rebase is finished, refresh/<name>
# exists, sits on the target and leaves nothing uncommitted; the run's
# summary says what it holds. Run contained (contain.sh --tree): the agent
# could write the clone's .git/config, so git here may run what it wrote
# (#131). NAME, OLD and NEW come from the job's environment.
#
#   left.sh <tokens.sh>
#
# tokens.sh by its path outside the sandbox (in there $RUNNER_TEMP is the
# sandbox's own /tmp).
set -euo pipefail
TOKENS="$1"
[ -f ../resolution.md ] || echo "(the agent wrote no resolution.md)" > ../resolution.md
if [ -d .git/rebase-merge ] || [ -d .git/rebase-apply ]; then
  git rebase --abort || true
  echo "::error::a rebase was left in progress; nothing pushed"; exit 1
fi
git rev-parse --verify -q "refresh/$NAME" >/dev/null || {
  if "$TOKENS" ../resolution.md; then
    { echo "## Not resolved"; cat ../resolution.md; } >> "$GITHUB_STEP_SUMMARY"
  fi
  echo "::error::the agent did not produce refresh/$NAME"; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo "::error::uncommitted changes left in the clone"; exit 1; }
git checkout -q "refresh/$NAME"
[ "$(git merge-base --is-ancestor "$NEW" HEAD && echo yes)" = yes ] || { echo "::error::refresh/$NAME is not on $NEW"; exit 1; }
# resolution.md reaches the summary and the PR in resolve-push, after its
# token check.
{
  echo "## refresh/$NAME on $NEW"
  echo "Fork commits before: $(git rev-list --count "$OLD..fullpod"); after: $(git rev-list --count "$NEW..HEAD")."
  echo '```'
  git log --oneline "$NEW..HEAD"
  echo '```'
} >> "$GITHUB_STEP_SUMMARY"
