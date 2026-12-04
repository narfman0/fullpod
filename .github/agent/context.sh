#!/usr/bin/env bash
# What the reviewer reads (agent.yml, review.md): the change as patches, so
# it needs no tools beyond reading. Run from the repo root.
#
#   context.sh <server|engine> <old-pin>
set -euo pipefail
LANE="$1" OLD_PIN="$2"
git diff origin/main...HEAD >.agent/product.patch
git log --format='%h %s' origin/main..HEAD >.agent/commits.txt
rm -f .agent/engine.patch .agent/review.md
pin=$(cat engine/mage.pin)
if [ "$LANE" = engine ] && [ "$pin" != "$OLD_PIN" ]; then
  git -C engine/mage log -p --format='commit %H%n%n%B' "$OLD_PIN..$pin" >.agent/engine.patch || true
fi
