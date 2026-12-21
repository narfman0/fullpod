#!/usr/bin/env bash
# What engine-upstream.yml's `resolve-push` job checks before it pushes the
# resolver's branch to the fork with the fork's write token
# (docs/engine-refresh.md "The resolver"). The resolver is an agent that
# read upstream's commits, and its job ran Maven, so its branch is judged
# here, in a fresh clone where nothing ran: it sits on the target, adds no
# more commits than the fork carries (plus the re-recorded fixture), and
# changes no file our fork commits do not change, with no symlink or
# submodule. Never the fork's own .github/, even where a fork commit
# changes it: its workflows run with the fork's secrets, and the token that
# pushes this branch has Workflows write (#131). Run inside that clone.
#
#   check-resolved.sh <old release> <target> <branch>
set -euo pipefail
OLD="$1" NEW="$2" BRANCH="$3"
FIXTURE=Mage.Player.Seat/src/test/resources/snapshots/foreign_permanent_exile.bin
bad=0
git merge-base --is-ancestor "$NEW" "$BRANCH" || { echo "::error::$BRANCH is not on $NEW"; exit 1; }
ours=$(git rev-list --count "$OLD..fullpod")
theirs=$(git rev-list --count "$NEW..$BRANCH")
if [ "$theirs" -gt $((ours + 1)) ]; then
  echo "::error::$BRANCH adds $theirs commits; the fork carries $ours (plus the fixture at most)"
  bad=1
fi
allowed=$( { git diff --no-renames --name-only "$OLD" fullpod; echo "$FIXTURE"; } | sort -u)
while IFS= read -r -d '' meta && IFS= read -r -d '' path; do
  dst=$(cut -d' ' -f2 <<<"$meta")
  case "$path" in
    .github | .github/*)
      echo "::error::$BRANCH changes $path: the fork's workflows are the owner's"; bad=1; continue ;;
  esac
  if ! grep -qxF -- "$path" <<<"$allowed"; then
    echo "::error::$BRANCH changes $path, which no fork commit changes"; bad=1
  fi
  case "$dst" in
    120000 | 160000) echo "::error::$BRANCH makes $path a symlink or submodule"; bad=1 ;;
  esac
done < <(git diff --no-renames --no-ext-diff --no-textconv --raw -z "$NEW" "$BRANCH")
exit "$bad"
