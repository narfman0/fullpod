#!/usr/bin/env bash
# Run a build whose code nobody read (third-party packages, upstream XMage at
# main's pin) in a job that will later hold a secret, so that nothing of it
# is left when the secret arrives (agent-fix.yml, before the fixer; #129).
#
#   contain.sh [--tree [--git]] <writable dir>... -- <command> [arg...]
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
#
# --tree: the whole workspace ($GITHUB_WORKSPACE, else the current
# directory) is writable too, every nested repository's .git included, but
# not the workspace's own .git: actions/checkout's post step runs git there,
# outside any sandbox, with the runtime token in its environment, so a
# core.fsmonitor written there would run beside it (#133). `--tree --git`
# leaves that .git writable as well, for the one command that needs it (the
# gate's `git stash`, in a tree the fixer could write already); every job
# that runs code in its tree also removes the .git before the post step.
# Only where the tree is untrusted already and every later step that reads
# it is contained as well (#131): the gate and the bundling after the fixer
# (whose Edit tool could write any file of the tree, a .git/config
# included), recheck's `make check`, upstream's build and harness. There
# the point is the processes, not the files: nothing the build started
# outlives it to read the environment of a later JavaScript action, whose
# ACTIONS_RUNTIME_TOKEN can make and replace the run's artifacts. The tree
# is named by the runner, never by git, whose config there is the tree's
# own (a core.worktree could name the actions' directory).
set -euo pipefail
tree=false
git=false
if [ "${1:-}" = --tree ]; then tree=true; shift; fi
if [ "$tree" = true ] && [ "${1:-}" = --git ]; then git=true; shift; fi
rw=()
while [ $# -gt 0 ] && [ "$1" != -- ]; do rw+=("$1"); shift; done
if [ "${1:-}" != -- ] || [ $# -lt 2 ] || { [ ${#rw[@]} -eq 0 ] && [ "$tree" = false ]; }; then
  echo "usage: contain.sh [--tree [--git]] <writable dir>... -- <command> [arg...]" >&2
  exit 2
fi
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
keep=("$HOME/.claude" "${RUNNER_TEMP:-/nonexistent}")
ro=()
if [ "$tree" = true ]; then
  top=$(realpath -- "${GITHUB_WORKSPACE:-$PWD}")
  for k in "${keep[@]}" "$HOME" /; do
    k=$(realpath -m -- "$k")
    case "$k/" in
      "$top"/*) echo "contain.sh: the tree $top may not be writable: it holds $k" >&2; exit 2 ;;
    esac
  done
  args+=(--bind "$top" "$top")
  # Bound after the tree, so it stays read-only inside it; a .git that is not
  # a directory any more is refused, not followed.
  if [ "$git" = false ] && { [ -e "$top/.git" ] || [ -L "$top/.git" ]; }; then
    [ -d "$top/.git" ] && [ ! -L "$top/.git" ] || { echo "contain.sh: $top/.git is not a directory" >&2; exit 2; }
    ro+=(--ro-bind "$top/.git" "$top/.git")
  fi
else
  top=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
  keep+=("$top/.git")
fi
bound=()
[ "$tree" = false ] || bound+=("$top")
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
  bound+=("$d")
  [ "$tree" = true ] || [ ! -e "$d/.git" ] || ro+=(--ro-bind "$d/.git" "$d/.git")
done
# The runner's own paths, as the command sees them: $RUNNER_TEMP and
# $TMPDIR are its private /tmp (tests and scripts make their temporary
# directories there; the real ones are read-only), and a file command ($GITHUB_OUTPUT, the
# summary, GITHUB_ENV, GITHUB_PATH, GITHUB_STATE) that is not in a
# directory it may write goes to /dev/null. A caller that wants an output
# points the variable into a writable directory of its own and reads it
# there, in the shape it expects (#131).
inside() {
  local p b
  p=$(realpath -m -- "$1")
  for b in "${bound[@]}"; do
    case "$p" in "$b"/*) return 0 ;; esac
  done
  return 1
}
envs=(--setenv RUNNER_TEMP /tmp --setenv TMPDIR /tmp)
for v in GITHUB_OUTPUT GITHUB_STEP_SUMMARY GITHUB_ENV GITHUB_PATH GITHUB_STATE; do
  val="${!v:-}"
  if [ -n "$val" ] && ! inside "$val"; then envs+=(--setenv "$v" /dev/null); fi
done
exec bwrap "${args[@]}" "${ro[@]}" "${envs[@]}" -- "$@"
