#!/usr/bin/env bash
# Fresh-clone setup for the XMage engine harness: clone our mage-bench fork at
# the pin in mage-bench.pin, sync its Python venv, build Java. There are no
# patches to apply any more — our changes are commits on the `fullpod` branch.
# Idempotent: re-running only re-checks-out when HEAD differs from the pin.
#
#   engine/setup-engine.sh            # everything
#   engine/setup-engine.sh --no-build # skip the ~6 min Maven build
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
MB="$HERE/mage-bench"
# Our fork of GregorStocks/mage-bench: upstream + our fixes as real commits on
# the `fullpod` branch (each one PR-shaped), plus the vendored XMage refreshed
# to a newer upstream release. Bump PIN after pushing to the fork.
UPSTREAM="https://github.com/narfman0/mage-bench"
PIN="$(cat "$HERE/mage-bench.pin")"
export PATH="$ROOT/tools/maven/bin:$HOME/.local/bin:$PATH"

command -v javac >/dev/null || { echo "need a JDK: sudo dnf install java-25-openjdk-devel"; exit 1; }
command -v uv >/dev/null || { echo "need uv: pip install --user uv"; exit 1; }
[ -x "$ROOT/tools/maven/bin/mvn" ] || {
  echo "Installing Maven into tools/maven"
  mkdir -p "$ROOT/tools" && cd "$ROOT/tools"
  curl -sSL -o maven.tgz https://dlcdn.apache.org/maven/maven-3/3.9.16/binaries/apache-maven-3.9.16-bin.tar.gz
  tar xzf maven.tgz && rm maven.tgz && mv apache-maven-3.9.16 maven
}

if [ ! -d "$MB/.git" ]; then
  git clone --filter=blob:none --branch fullpod "$UPSTREAM" "$MB"
fi
if [ "$(git -C "$MB" rev-parse HEAD)" != "$PIN" ]; then
  echo "Checking out mage-bench $PIN"
  git -C "$MB" fetch -q origin
  git -C "$MB" checkout -q "$PIN"
fi

(cd "$MB" && uv sync -q)
[ -f "$MB/.env" ] || echo "NOTE: put ANTHROPIC_API_KEY=... in $MB/.env for AI pilots"
[ "${1:-}" = "--no-build" ] && exit 0
(cd "$MB" && make build)
echo "Engine ready. Run: make server (from repo root)"
