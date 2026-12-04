#!/usr/bin/env bash
# Land an approved agent fix (agent.yml): rebase onto main (re-running
# `make check` when main moved), push an engine fix's fork commit to
# `fullpod` and tag it `pin/<date>`, then fast-forward `main`. Run from a copy
# taken before the agent ran. Needs GH_TOKEN (contents: write here) and, for
# the engine lane, FORK_TOKEN. Prints the landed sha to $GITHUB_OUTPUT.
#
#   land.sh <issue> <server|engine> <old-pin>
set -euo pipefail
N="$1" LANE="$2" OLD_PIN="$3"
origin="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
fork="https://x-access-token:${FORK_TOKEN:-}@github.com/narfman0/mage.git"
fork_done=false

# Uncommitted leftovers never land (.agent/ is ignored, so it stays).
git stash -q --include-untracked || true

for try in 1 2 3; do
  git fetch -q "$origin" main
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
  pin=$(cat engine/mage.pin)
  if [ "$LANE" = engine ] && [ "$pin" != "$OLD_PIN" ] && [ "$fork_done" = false ]; then
    # Fast-forward only: a fork that moved since the run started refuses it.
    git -C engine/mage push -q "$fork" "$pin:refs/heads/fullpod"
    date=$(date -u +%F)
    taken=$(git -C engine/mage ls-remote --tags "$fork" "refs/tags/pin/$date*" | sed -e 's#.*refs/tags/##' -e 's/\^{}$//' | sort -u)
    for letter in "" b c d e f g h i j k l m n o p q r s t u v w x y z; do
      grep -qx "pin/$date$letter" <<<"$taken" || { tag="pin/$date$letter"; break; }
    done
    git -C engine/mage tag "$tag" "$pin"
    git -C engine/mage push -q "$fork" "refs/tags/$tag"
    echo "Fork: fullpod and $tag at ${pin:0:12}" | tee -a "$GITHUB_STEP_SUMMARY"
    fork_done=true
  fi
  if git push -q "$origin" HEAD:main; then
    sha=$(git rev-parse HEAD)
    echo "sha=$sha" >>"$GITHUB_OUTPUT"
    echo "Landed #$N on main at ${sha:0:12} (try $try)" | tee -a "$GITHUB_STEP_SUMMARY"
    exit 0
  fi
  echo "main moved during the push; again"
done
echo "::error::could not push to main in three tries" | tee .agent/land.log
[ "$fork_done" = false ] || echo "The fork's fullpod is at ${pin:0:12} but main's pin is not: land the pin by hand (engine-pin.yml on that commit)." | tee -a .agent/land.log
exit 1
