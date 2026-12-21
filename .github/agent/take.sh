#!/usr/bin/env bash
# Take one file an artifact brought into the directory an agent reads
# (.agent/; agent-fix.yml, agent-review.yml). Artifacts are downloaded under
# $RUNNER_TEMP, outside the workspace, and only named files come in from
# there, because an artifact a fix job uploaded is the fixer's to shape: a
# `report.md` that is a directory holding a CLAUDE.md, a file that replaces
# the issue the reviewer judges against, a file too large to read (#127).
#
#   take.sh <src> <dst> [max bytes, default 256 KiB] [sha256]
#
# Copies <src> to <dst> only when it is a regular file, not a symlink, and
# no larger than the cap; otherwise leaves <dst> absent and says why on
# stderr, and exits 0 (a fixer that wrote no report is not an error). With a
# sha256 (the digest `pick` computed for the issue), anything but that exact
# file fails: exit 1, and <dst> stays absent.
set -euo pipefail
src="$1" dst="$2" max="${3:-262144}" want="${4:-}"
rm -f -- "$dst"
refuse() {
  echo "take.sh: $src not taken: $1" >&2
  [ -z "$want" ] || exit 1
  exit 0
}
[ ! -L "$src" ] || refuse "a symlink"
[ -e "$src" ] || refuse "absent"
[ -f "$src" ] || refuse "not a regular file"
[ "$(stat -c %s -- "$src")" -le "$max" ] || refuse "larger than $max bytes"
if [ -n "$want" ]; then
  [ "$(sha256sum -- "$src" | cut -d' ' -f1)" = "$want" ] || refuse "not the file pick wrote (sha256 differs)"
fi
cp -- "$src" "$dst"
