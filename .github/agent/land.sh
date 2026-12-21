#!/usr/bin/env bash
# The agent workflow's writes to git (agent-run.yml, the `finish` job). Run
# from a fresh checkout of `main` that no agent has run in, as a copy the
# job took before it downloaded anything (`finish` never runs a script from
# a tree it fetched). What the other jobs hand over is git bundles: the fix
# on `agent/issue-N` (product.bundle) and, for an engine fix, the fork's
# commits on `agent/issue-N` (engine.bundle, on top of the old pin).
#
# Nothing in them is checked out where a later step runs: the commits are
# judged on git objects first (scope.sh: nothing under .github/, .claude/,
# .agents/, no .mcp.json, no symlink or submodule, renames off), then
# rebased in a clone of its own under a temporary directory. The job's git
# has hooks off (core.hooksPath=/dev/null) and no system config, and its
# HOME is new.
#
#   land.sh land    <issue> <server|engine> <old-pin> <base> <bundles> <head> [<engine head>]
#       <head> is the commit the review job approved, <engine head> the
#       fork commit it read up to when the fix moves the pin (the review
#       job's `engine_head`): the fork moves only to that commit, which the
#       pin must name (#131). Rebase <head> onto
#       `main` (only `main` moving since the checks; CI on `main` runs
#       them again), for an engine fix fast-forward the fork's `fullpod`
#       to the new pin and tag it `pin/<date>`, then fast-forward `main`.
#       Prints the landed sha to $GITHUB_OUTPUT.
#   land.sh handoff <issue> <server|engine> <old-pin> <base> <bundles>
#       Push the work so far to `agent/issue-N` here and on the fork,
#       unless it reaches outside its scope.
#
# <base> is the commit of `main` the run started from (`pick`): the product
# commits are judged against it, and a history that does not descend from
# it is refused, before a land and before a hand-off (#129).
#
# Needs GH_TOKEN (contents: write) and, for the engine lane, FORK_TOKEN.
# LAND_ORIGIN, LAND_FORK and LAND_FORK_READ replace the GitHub URLs
# (test_workflows.py runs it against local repositories).
set -euo pipefail
MODE="$1" N="$2" LANE="$3" OLD_PIN="$4" BASE="$5" B="$6" HEAD_SHA="${7:-}" ENGINE_HEAD="${8:-}"
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=scope.sh
. "$here/scope.sh"
origin="${LAND_ORIGIN:-https://x-access-token:${GH_TOKEN:-}@github.com/${GITHUB_REPOSITORY:-}.git}"
fork="${LAND_FORK:-https://x-access-token:${FORK_TOKEN:-}@github.com/narfman0/mage.git}"
fork_read="${LAND_FORK_READ:-https://github.com/narfman0/mage.git}"
B=$(cd "$B" && pwd)
mkdir -p .agent
LOG="$PWD/.agent/land.log"
say() { echo "$*" | tee -a "$LOG" >&2; }

# A clone of this checkout (main's history) to work in, so nothing the
# bundle carries is ever written to the tree the job's later steps run from.
work=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/land.XXXXXX")
git clone -q --no-checkout "$PWD" "$work/repo"
cd "$work/repo"

# The fork's commits, in a repository of their own: the old pin alone
# (depth 1), then the bundle on top of it. Prints the repository's path, or
# fails when they reach outside their scope (the fork's own .github/ runs
# with the fork's secrets).
fork_repo() {
  local e
  e=$(mktemp -d "$work/fork.XXXXXX")
  git init -q --bare "$e"
  git -C "$e" fetch -q --depth=1 "$fork_read" "$OLD_PIN"
  git -C "$e" fetch -q --no-tags "$B/engine.bundle" "refs/heads/agent/issue-$N:refs/heads/fix"
  local refused
  if ! refused=$(cd "$e" && scope_refused "$OLD_PIN" refs/heads/fix); then
    say "::error::the fork commits reach outside what the agents may change:"
    say "$refused"
    return 1
  fi
  echo "$e"
}

# The product commits on top of the main the run started from, judged
# before anything is checked out.
product_in_scope() {
  local refused
  if ! refused=$(scope_refused "$BASE" refs/agent/fix "$LANE"); then
    say "::error::the change reaches outside what the agents may change:"
    say "$refused"
    return 1
  fi
}

if [ "$MODE" = handoff ]; then
  if [ -f "$B/product.bundle" ]; then
    git fetch -q --no-tags "$B/product.bundle" "refs/heads/agent/issue-$N:refs/agent/fix"
    if product_in_scope; then
      git push -q -f "$origin" "refs/agent/fix:refs/heads/agent/issue-$N"
      echo "Pushed agent/issue-$N"
    else
      say "Not pushed: the branch stays in the run's bundles for a day."
    fi
  fi
  if [ "$LANE" = engine ] && [ -f "$B/engine.bundle" ]; then
    if e=$(fork_repo); then
      git -C "$e" push -q -f "$fork" "refs/heads/fix:refs/heads/agent/issue-$N"
      echo "Pushed agent/issue-$N on the fork"
    fi
  fi
  exit 0
fi

[ "$MODE" = land ] || { echo "land.sh: land or handoff, not $MODE" >&2; exit 2; }
[ -f "$B/product.bundle" ] || { say "::error::no commits were handed over"; exit 1; }
[ -n "$HEAD_SHA" ] || { say "::error::no approved commit was named"; exit 1; }
git fetch -q --no-tags "$B/product.bundle" "refs/heads/agent/issue-$N:refs/agent/fix"
[ "$(git rev-parse refs/agent/fix)" = "$HEAD_SHA" ] || { say "::error::the bundle is not the commit the review approved ($HEAD_SHA)"; exit 1; }
git fetch -q "$origin" main
product_in_scope || exit 1
git checkout -q --detach refs/agent/fix
fork_done=false

for try in 1 2 3; do
  [ "$try" = 1 ] || git fetch -q "$origin" main
  if ! git merge-base --is-ancestor FETCH_HEAD HEAD; then
    git rebase -q FETCH_HEAD || {
      git rebase --abort
      say "::error::main moved after the checks and the fix no longer rebases onto it; the fix needs the owner"
      exit 1
    }
    echo "main moved after the checks; rebased without re-running them (CI on main runs them)" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
  fi
  # Again on what would land: a rebase can only bring main's own changes,
  # but this is the commit that is pushed.
  if ! refused=$(scope_refused FETCH_HEAD HEAD "$LANE"); then
    say "::error::the change reaches outside what the agents may change:"
    say "$refused"
    exit 1
  fi
  pin=$(git show HEAD:engine/mage.pin)
  if [ "$LANE" = engine ] && [ "$pin" != "$OLD_PIN" ] && [ "$fork_done" = false ]; then
    [ -f "$B/engine.bundle" ] || { say "::error::the pin moves but no fork commits were handed over"; exit 1; }
    [ -n "$ENGINE_HEAD" ] && [ "$ENGINE_HEAD" = "$pin" ] || {
      say "::error::the pin moves to $pin, but the review read the fork up to '${ENGINE_HEAD:-nothing}'"; exit 1; }
    e=$(fork_repo) || exit 1
    [ "$(git -C "$e" rev-parse refs/heads/fix)" = "$pin" ] || { say "::error::the fork's commits do not end at the new pin ($pin)"; exit 1; }
    # Fast-forward only: a fork that moved since the run started refuses it.
    git -C "$e" push -q "$fork" "$pin:refs/heads/fullpod"
    date=$(date -u +%F)
    taken=$(git ls-remote --tags "$fork_read" "refs/tags/pin/$date*" | sed -e 's#.*refs/tags/##' -e 's/\^{}$//' | sort -u)
    for letter in "" b c d e f g h i j k l m n o p q r s t u v w x y z; do
      grep -qx "pin/$date$letter" <<<"$taken" || { tag="pin/$date$letter"; break; }
    done
    git -C "$e" tag "$tag" "$pin"
    git -C "$e" push -q "$fork" "refs/tags/$tag"
    echo "Fork: fullpod and $tag at ${pin:0:12}" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
    fork_done=true
  fi
  if git push -q "$origin" HEAD:refs/heads/main; then
    sha=$(git rev-parse HEAD)
    echo "sha=$sha" >>"${GITHUB_OUTPUT:-/dev/null}"
    echo "Landed #$N on main at ${sha:0:12} (try $try)" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
    exit 0
  fi
  echo "main moved during the push; again"
done
say "::error::could not push to main in three tries"
[ "$fork_done" = false ] || say "The fork's fullpod is at ${pin:0:12} but main's pin is not: land the pin by hand (engine-pin.yml on that commit)."
exit 1
