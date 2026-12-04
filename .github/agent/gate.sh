#!/usr/bin/env bash
# The agent workflow's own checks after each fix round (agent.yml; the
# agent's word that it ran them is not enough). Run from the repo root, from
# a copy the workflow took before the agent ran, so the agent cannot edit the
# gate it is judged by. Writes .agent/gate.log, whose last line is the
# result, and `result=pass|fail|empty` to $GITHUB_OUTPUT. Always exits 0: the
# workflow decides what a result means.
#
#   gate.sh <issue> <server|engine> [old-pin]
set -uo pipefail
N="$1" LANE="$2" OLD_PIN="${3:-}"
LOG=.agent/gate.log
mkdir -p .agent
: >"$LOG"
say() { echo "$*" | tee -a "$LOG"; }
stashed=0
result() {
  # Hand uncommitted work back, so a next round can still commit it.
  [ "$stashed" = 0 ] || git stash pop -q || say "note: could not restore the uncommitted changes (git stash list)"
  say "GATE: $1"; echo "result=$1" >>"${GITHUB_OUTPUT:-/dev/null}"; exit 0
}
fail=0
step() {
  local name="$1"; shift
  say "== $name"
  if "$@" >>"$LOG" 2>&1; then say "ok: $name"; else say "FAILED: $name"; fail=1; fi
}

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  # Judge the commits, not the working tree: only commits land.
  say "note: uncommitted changes to tracked files are not judged: $(git status --porcelain --untracked-files=no | tr '\n' ' ')"
  git stash -q && stashed=1
fi
if [ "$(git rev-list --count origin/main..HEAD)" = 0 ]; then
  result empty
fi
touched=$(git diff --name-only origin/main...HEAD)
if grep -q '^\.github/' <<<"$touched"; then
  say "FAILED: the change touches .github/, which the agent may not: $(grep '^\.github/' <<<"$touched" | tr '\n' ' ')"
  result fail
fi
git log --format=%B origin/main..HEAD | grep -q "Closes #$N\b" || say "note: no commit says Closes #$N; the workflow closes the issue itself"

if [ "$LANE" = engine ]; then
  pin=$(cat engine/mage.pin)
  if [ "$pin" = "$OLD_PIN" ]; then
    say "note: engine/mage.pin is unchanged; a product-only fix"
  else
    [ "$(git -C engine/mage rev-parse HEAD)" = "$pin" ] || { say "FAILED: engine/mage HEAD is not engine/mage.pin ($pin)"; fail=1; }
    git -C engine/mage merge-base --is-ancestor "$OLD_PIN" "$pin" || { say "FAILED: the new pin does not descend from the old one ($OLD_PIN)"; fail=1; }
    [ -z "$(git -C engine/mage status --porcelain --untracked-files=no)" ] || say "note: uncommitted changes in engine/mage are not part of the pin"
  fi
  export MAVEN_OPTS="${MAVEN_OPTS:--Xmx8g}"
  step "engine build at the pin" engine/setup-engine.sh
  # shellcheck disable=SC2016 # $HOME expands in the inner shell
  step "seat harness" bash -c 'cd engine/mage && mvn -B -Dmaven.repo.local="$HOME/.m2-fullpod-engine/repository" -Dmaven.build.cache.enabled=false test -pl Mage.Player.Seat'
  step "golden games" make goldens
fi
step "make check" make check

[ "$fail" = 0 ] && result pass
result fail
