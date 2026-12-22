#!/usr/bin/env bash
# Before an upload of anything code nobody read could write (#133): the
# upload action follows symlinks, and it reads them outside any sandbox, so a
# link to /proc/self/environ, the job's real /tmp or any file the runner's
# user can read would put that in an artifact anyone can download once the
# repository is public. Each upload of such a path runs only when this
# passed (its `if:` names this step's outcome; test_workflows.py).
#
#   no-links.sh <path>...
#
# Exits 1, naming what it found, when a path is reached through a symlink
# (it or a directory above it), or anything under it is a symlink or
# neither a file nor a directory. A path that does not exist is fine: the
# upload ignores it. Nothing is removed (a removal would follow a link
# above the path); the upload is skipped instead. Run it after every
# contained step: no process of them is left to plant a link afterwards.
set -euo pipefail
bad=0
for p in "$@"; do
  [ -e "$p" ] || [ -L "$p" ] || continue
  if [ "$(realpath -m -s -- "$p")" != "$(realpath -m -- "$p")" ]; then
    echo "::error::$p is reached through a symlink; not uploaded"
    bad=1
    continue
  fi
  found=$(find "$p" \( -type l -o ! \( -type f -o -type d \) \) -print -quit)
  if [ -n "$found" ]; then
    echo "::error::$found is a symlink or not a regular file; $p is not uploaded"
    bad=1
  fi
done
exit "$bad"
