#!/usr/bin/env bash
# Run a build whose code nobody read (third-party packages, upstream XMage at
# main's pin) in a job that will later hold a secret, so that nothing of it
# is left when the secret arrives (agent-fix.yml, before the fixer; #129).
#
#   contain.sh <writable dir>... -- <command> [arg...]
#
# The command runs in bubblewrap (sandbox.sh makes it ready): its own PID
# namespace, so every process it forked dies when it ends (one left behind
# could read the Claude process's environment, same uid); the whole
# filesystem read-only but the directories named, so it cannot write
# ~/.claude (settings the action merges), $RUNNER_TEMP (the job's scripts,
# GITHUB_ENV, the artifacts), the action's own code or a .git (hooks and
# config run by the git steps after it); a private /tmp and /run, so no
# Docker or D-Bus socket to start something outside; and no_new_privs, so no
# sudo. It keeps the network: the builds download.
#
# A writable directory that holds a repository keeps that .git read-only.
# $HOME, /, the workspace's root and anything above ~/.claude, $RUNNER_TEMP
# or a .git are refused as writable directories.
set -euo pipefail
rw=()
while [ $# -gt 0 ] && [ "$1" != -- ]; do rw+=("$1"); shift; done
[ "${1:-}" = -- ] && [ $# -gt 1 ] && [ ${#rw[@]} -gt 0 ] || {
  echo "usage: contain.sh <writable dir>... -- <command> [arg...]" >&2
  exit 2
}
shift
args=(
  --unshare-all --share-net --die-with-parent --new-session
  --ro-bind / / --dev /dev --proc /proc
  --tmpfs /tmp --tmpfs /var/tmp --tmpfs /run
)
# Ubuntu's /etc/resolv.conf is a link into /run (systemd-resolved's stub):
# that directory comes back, read-only, or names stop resolving.
dns=$(dirname "$(realpath -m /etc/resolv.conf)")
case "$dns" in /run/*) args+=(--ro-bind-try "$dns" "$dns") ;; esac
top=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
keep=("$HOME/.claude" "${RUNNER_TEMP:-/nonexistent}" "$top/.git")
ro=()
for d in "${rw[@]}"; do
  mkdir -p -- "$d"
  d=$(realpath -- "$d")
  for k in "${keep[@]}"; do
    k=$(realpath -m -- "$k")
    case "$k/" in
      "$d"/*) echo "contain.sh: $d may not be writable: it holds $k" >&2; exit 2 ;;
    esac
  done
  [ "$d" != "$top" ] && [ "$d" != "$(realpath -- "$HOME")" ] || {
    echo "contain.sh: $d may not be writable" >&2
    exit 2
  }
  args+=(--bind "$d" "$d")
  [ ! -e "$d/.git" ] || ro+=(--ro-bind "$d/.git" "$d/.git")
done
exec bwrap "${args[@]}" "${ro[@]}" -- "$@"
