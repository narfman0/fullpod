#!/usr/bin/env bash
# Take one file an artifact brought into the directory an agent reads or a
# comment is made from (.agent/; agent-fix.yml, agent-review.yml,
# agent-run.yml `finish`, engine-pin.yml `verdict-post`). Artifacts are
# downloaded under $RUNNER_TEMP, outside the workspace, and only named files
# come in from there, because an artifact a fix job uploaded is the fixer's
# to shape: a `report.md` that is a directory holding a CLAUDE.md, a file
# that replaces the issue the reviewer judges against (#127). And any job of
# the run that ran untrusted code before a JS action could replace an
# artifact by name, so a file is taken by the digest the job that wrote it
# gave as an output (#129).
#
#   take.sh <src> <dst> [max bytes, default 256 KiB] [sha256]
#
# Copies <src> to <dst> only when it is a regular file, not a symlink;
# otherwise leaves <dst> absent and says why on stderr, and exits 0 (a fixer
# that wrote no report is not an error). A file larger than the cap keeps
# its last <max> bytes under a line that says so (a long gate log's end is
# where it failed). With a sha256, anything but that exact file (judged
# whole, before any cut) fails: exit 1, and <dst> stays absent.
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
if [ -n "$want" ]; then
  [ "$(sha256sum -- "$src" | cut -d' ' -f1)" = "$want" ] || refuse "not the file its job wrote (sha256 differs)"
fi
size=$(stat -c %s -- "$src")
if [ "$size" -le "$max" ]; then
  cp -- "$src" "$dst"
else
  echo "take.sh: $src is $size bytes; keeping its last $max" >&2
  { echo "[the first $((size - max)) of $size bytes are cut; the run's artifact has them all]"; tail -c "$max" -- "$src"; } >"$dst"
fi
