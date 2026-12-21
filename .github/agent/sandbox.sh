#!/usr/bin/env bash
# The sandbox Claude Code puts an agent's shell in, made ready on the runner
# before any Claude Code step (every job that runs one; test_workflows.py).
#
# CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 runs each shell command inside
# bubblewrap, in its own PID namespace, with the subscription token, the API
# key and the runner's tokens scrubbed from its environment. ubuntu-latest
# has bwrap but not socat, and AppArmor there refuses the unprivileged user
# namespace bwrap needs; the pinned action installs both only when
# `allowed_non_write_users` is set, which no workflow here sets. Without
# them every shell command is refused and the agent still exits `success`,
# having done nothing (proved on a runner, 2026-12-21, #124). So: install,
# allow the namespace, and fail the job unless a sandbox actually starts.
set -euo pipefail
for i in 1 2 3; do
  sudo apt-get update -qq && sudo apt-get install -y -qq --no-install-recommends bubblewrap socat >/dev/null && break
  echo "apt-get attempt $i failed; again"
  sleep 5
done
if [ -f /proc/sys/kernel/apparmor_restrict_unprivileged_userns ]; then
  sudo sysctl -q -w kernel.apparmor_restrict_unprivileged_userns=0
fi
command -v socat >/dev/null || { echo "::error::socat is not installed; the agent's shell would not start"; exit 1; }
bwrap --unshare-user --unshare-pid --die-with-parent --ro-bind / / --proc /proc --dev /dev true || {
  echo "::error::bubblewrap cannot start a sandbox here; the agent's shell would not start"
  exit 1
}
echo "sandbox ready: $(bwrap --version), socat $(socat -V 2>/dev/null | sed -n 's/^socat version \([^ ]*\).*/\1/p')"
