#!/usr/bin/env bash
# What engine-upstream.yml's `refresh-push` job pushes after a clean rebase
# (docs/engine-refresh.md). The `refresh` job rebased the fork, built it and
# ran upstream's code, so nothing it hands over is taken on its word: this
# redoes the rebase in a fresh clone, where nothing was built, and takes
# from the handed bundle at most one commit on top, the harness's
# re-recorded snapshot fixture, and only when the rest of the handed tree is
# the one this rebase made. Run inside that clone, hooks off.
#
#   take-refresh.sh <old release> <target> <refresh.bundle>
#
# The clone has `fullpod` as the fork has it now and <target> fetched; the
# bundle holds `fullpod` rebased (`git bundle create … fullpod ^<target>`).
# Leaves `fullpod` at the commit to push, or fails saying why.
set -euo pipefail
OLD="$1" NEW="$2" BUNDLE="$3"
FIXTURE=Mage.Player.Seat/src/test/resources/snapshots/foreign_permanent_exile.bin
git fetch -q "$BUNDLE" "refs/heads/fullpod:refs/handed/fullpod"
handed=refs/handed/fullpod
git checkout -q fullpod
git rebase -q --onto "$NEW" "$OLD" fullpod || {
  git rebase --abort || true
  echo "::error::the rebase the refresh job reported clean conflicts here; nothing pushed"
  exit 1
}
tree() { git rev-parse "$1^{tree}"; }
if [ "$(tree "$handed")" = "$(tree fullpod)" ]; then
  echo "The handed branch's tree is the one this rebase made."
  exit 0
fi
# One commit on top, changing the fixture alone.
if [ "$(git rev-list --parents -n1 "$handed" | wc -w)" = 2 ] \
  && [ "$(tree "$handed^")" = "$(tree fullpod)" ] \
  && [ "$(git diff --no-renames --name-only "$handed^" "$handed")" = "$FIXTURE" ] \
  && [ "$(git diff --no-renames --raw "$handed^" "$handed" | awk '{print $2}')" = 100644 ]; then
  msg=$(git log -1 --format=%B "$handed")
  sha=$(git commit-tree "$(tree "$handed")" -p fullpod -m "$msg")
  git update-ref refs/heads/fullpod "$sha"
  git checkout -q fullpod
  echo "The handed branch is this rebase plus the re-recorded fixture."
  exit 0
fi
echo "::error::the handed branch is not this rebase (nor it plus the re-recorded fixture alone); nothing pushed"
exit 1
