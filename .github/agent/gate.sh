#!/usr/bin/env bash
# The agent workflow's own checks after each fix round (agent-fix.yml; the
# agent's word that it ran them is not enough). Run from the repo root, from
# a copy the workflow took before the agent ran. It runs in the fixer's own
# job, so it is the fixer's feedback, not the guard: the review job reads
# the change where nothing of it ran, and land.sh judges its scope again.
# Writes .agent/gate.log, whose last line is the result, and
# `result=pass|fail|empty` to $GITHUB_OUTPUT. Always exits 0: the workflow
# decides what a result means.
#
#   gate.sh <issue> <server|engine> <old-pin> <base>
#
# <base> is the main the fix was cut from (`pick`); the scope is judged
# against it, as the review job and land.sh judge it.
set -uo pipefail
N="$1" LANE="$2" OLD_PIN="${3:-}" BASE="${4:-}"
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

# The fixer's sandbox leaves empty files at the root of the tree it worked
# in: with CLAUDE_CODE_SUBPROCESS_ENV_SCRUB (the Fix step) Claude Code makes
# `package.json`, `bunfig.toml`, `.npmrc`, `.yarnrc*`, `.gitmodules`, the
# lockfiles and `.env*` there as stubs when its session starts, and they
# outlive it. Vite's config load parses every package.json above `web/`, so
# `make check` failed on the empty one whatever the fix was (the first three
# runs, 2026-12-31). An empty file git does not track is no part of the
# commits judged here and is not in the tree `recheck` checks, so it goes,
# named in the log. What stays: a file with content, a tracked file (a
# commit that adds an empty package.json fails here as it does in recheck),
# a link, anything below the root, and everything when git cannot answer.
stubs=()
for f in * .[!.]*; do
  { [ -f "$f" ] && [ ! -L "$f" ] && [ ! -s "$f" ]; } || continue
  [ -n "$(git ls-files --others -- "$f" 2>/dev/null)" ] || continue
  rm -f -- "$f" && stubs+=("$f")
done
[ ${#stubs[@]} -eq 0 ] || say "note: removed empty untracked files at the root, which are no part of the commits (the fixer's sandbox leaves such stubs): ${stubs[*]}"

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  # Judge the commits, not the working tree: only commits land.
  say "note: uncommitted changes to tracked files are not judged: $(git status --porcelain --untracked-files=no | tr '\n' ' ')"
  git stash -q && stashed=1
fi
if [ "$(git rev-list --count "$BASE..HEAD" 2>/dev/null)" = 0 ]; then
  result empty
fi
# shellcheck source=scope.sh
. "$(dirname "$0")/scope.sh"
if ! refused=$(scope_refused "$BASE" HEAD "$LANE"); then
  say "FAILED: the change reaches outside what the agent may change (land.sh refuses it too): $(tr '\n' ' ' <<<"$refused")"
  result fail
fi
grep -q "Closes #$N\b" <<<"$(git log --format=%B "$BASE..HEAD")" || say "note: no commit says Closes #$N; the workflow closes the issue itself"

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
