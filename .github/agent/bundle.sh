#!/usr/bin/env bash
# The fix round's commits as git bundles (agent-fix.yml, after the gate).
# Run contained (contain.sh --tree): the repository is the fixer's by now
# (its Edit tool reaches .git/config, so a git command here could run what
# it wrote there), and nothing git starts may outlive the step and read the
# upload action's ACTIONS_RUNTIME_TOKEN (#131).
#
#   bundle.sh <issue> <server|engine> <old-pin> <base> <out dir>
#
# Writes <out>/product.bundle (agent/issue-N on top of <base>) when the
# branch has commits, and <out>/engine.bundle (the fork's agent/issue-N on
# top of <old-pin>) when an engine fix moved the fork.
set -euo pipefail
N="$1" LANE="$2" OLD_PIN="$3" BASE="$4" B="$5"
mkdir -p "$B"
br="refs/heads/agent/issue-$N"
if [ "$(git rev-list --count "$BASE..$br")" != 0 ]; then
  git bundle create -q "$B/product.bundle" "$br" "^$BASE"
fi
if [ "$LANE" = engine ] && [ -d engine/mage ] && [ "$(git -C engine/mage rev-parse "$br" 2>/dev/null)" != "$OLD_PIN" ]; then
  git -C engine/mage bundle create -q "$B/engine.bundle" "$br" "^$OLD_PIN" || true
fi
ls -la "$B"
