#!/usr/bin/env bash
# The sandbox Claude Code puts an agent's shell in, made ready on the runner
# before any Claude Code step and any code nobody read (every job that runs
# either; test_workflows.py), and then the end of root on that runner.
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

# Last, the runner's root goes, for the rest of the job (#133). Passwordless
# sudo let any process of the job read Runner.Worker's memory
# (/proc/<pid>/mem), which holds every secret of the job until it ends; the
# Docker socket is root by another name (the runner's user is in its group).
# Every job that runs an agent or code nobody read runs this script before
# either, so after it no process of the job, contained or not (a git hook
# or fsmonitor a post step runs in the tree), can be root again: no sudoers
# rule, no setuid program, no Docker. Yama's ptrace scope stays at least 1,
# so a process of the runner's user reads the memory of its own children
# only, never of the runner that started it.
sudo systemctl stop docker.socket docker.service containerd.service >/dev/null 2>&1 || true
sudo rm -f /var/run/docker.sock /run/docker.sock /run/containerd/containerd.sock
if [ "$(cat /proc/sys/kernel/yama/ptrace_scope 2>/dev/null || echo 0)" -lt 1 ]; then
  sudo sysctl -q -w kernel.yama.ptrace_scope=1
fi
# Where programs live (a scan of all of /usr and /opt takes a minute on a
# fresh runner; nothing setuid sits deeper than these depths there).
setuid_root() {
  { find /usr/bin /usr/sbin /usr/local/bin /usr/local/sbin -xdev -type f -perm -4000 -user root
    find /usr/lib /usr/libexec -maxdepth 4 -xdev -type f -perm -4000 -user root
    find /opt -maxdepth 5 -xdev -type f -perm -4000 -user root
  } 2>/dev/null
}
# One root shell takes the setuid bits (sudo's among them) and the rules: a
# program the runner's user cannot reach (find skips it) it cannot run.
setuid_root | sudo sh -c "xargs -r -d '\n' chmod u-s; rm -rf /etc/sudoers.d; : > /etc/sudoers"
if sudo -n true 2>/dev/null; then
  echo "::error::sudo still works; the job's secrets would be readable from the runner's memory"
  exit 1
fi
left=$(setuid_root | head -3 | tr '\n' ' ')
if [ -n "$left" ]; then
  echo "::error::a setuid-root program is left: $left"
  exit 1
fi
if [ -S /var/run/docker.sock ] || [ -S /run/docker.sock ]; then
  echo "::error::the Docker socket is still there"
  exit 1
fi
[ "$(cat /proc/sys/kernel/yama/ptrace_scope)" -ge 1 ] || { echo "::error::ptrace scope is 0"; exit 1; }
echo "root is gone for the rest of the job: no sudo, no setuid program, no Docker, ptrace scope $(cat /proc/sys/kernel/yama/ptrace_scope)"
