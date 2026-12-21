#!/usr/bin/env bash
# Before an agent's text is posted where the log's secret masking does not
# reach (an issue or PR comment, a PR body, the run summary, the owner's
# mail): does any of these files hold something shaped like a credential?
#
#   tokens.sh <file>...
#
# Exits 1 and names each file that does (never the match), 0 when none
# does; a missing file is skipped. The shapes: Anthropic keys and OAuth
# tokens (sk-ant-), GitHub tokens of every kind (ghp_ gho_ ghu_ ghs_ ghr_,
# github_pat_), and an x-access-token URL.
set -uo pipefail
PATTERN='sk-ant-|gh[pousr]_[A-Za-z0-9]{20}|github_pat_[A-Za-z0-9_]{20}|x-access-token:[^@[:space:]]{8}'
found=0
for f in "$@"; do
  [ -f "$f" ] || continue
  if grep -Eq -e "$PATTERN" -- "$f"; then
    echo "::warning::$(basename "$f") holds something shaped like a token; it is not posted"
    found=1
  fi
done
exit "$found"
