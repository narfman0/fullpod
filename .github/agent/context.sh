#!/usr/bin/env bash
# What the reviewer reads (agent-review.yml, review.md): the change as
# patches, so it needs no tools beyond reading. Run from the repo root of a
# checkout of `main` (origin/main is the fix's base); the fix is a branch
# there, never checked out, so nothing it carries runs or configures the
# reviewer (a .claude/ in the fix would be its settings and hooks).
#
#   context.sh <server|engine> <old-pin> [fix ref, default HEAD]
set -euo pipefail
LANE="$1" OLD_PIN="$2" FIX="${3:-HEAD}"
git diff --no-ext-diff --no-textconv origin/main..."$FIX" >.agent/product.patch
git log --format='%h %s' origin/main.."$FIX" >.agent/commits.txt
rm -f .agent/engine.patch .agent/review.md
pin=$(git show "$FIX:engine/mage.pin")
# A moved pin is read with its fork commits or not at all: no patch, no
# review (#131; the review job holds the fork commits to the pin).
if [ "$LANE" = engine ] && [ "$pin" != "$OLD_PIN" ]; then
  git -C engine/mage log -p --no-ext-diff --no-textconv --format='commit %H%n%n%B' "$OLD_PIN..$pin" >.agent/engine.patch
fi
