#!/usr/bin/env bash
# Fresh-clone setup for the XMage engine harness: clone mage-bench at the
# pinned upstream commit, apply our patches, sync its Python venv, build Java.
# Idempotent: re-running re-applies only if the tree is clean/unpatched.
#
#   spike/setup-engine.sh            # everything
#   spike/setup-engine.sh --no-build # skip the ~6 min Maven build
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
MB="$HERE/mage-bench"
UPSTREAM="https://github.com/GregorStocks/mage-bench"
PIN="b81453e887e7935b1162ef3cbc7dd2485a3303a6"   # patches apply against this
PATCH="$HERE/patches/mage-bench.patch"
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
  git clone --filter=blob:none "$UPSTREAM" "$MB"
  git -C "$MB" checkout -q "$PIN"
fi
if ! git -C "$MB" apply --check -R "$PATCH" >/dev/null 2>&1; then
  echo "Applying $PATCH"
  git -C "$MB" apply "$PATCH"
else
  echo "Patches already applied"
fi

(cd "$MB" && uv sync -q)
[ -f "$MB/.env" ] || echo "NOTE: put ANTHROPIC_API_KEY=... in $MB/.env for AI pilots"
[ "${1:-}" = "--no-build" ] && exit 0
(cd "$MB" && make build)
echo "Engine ready. Run: make server (from repo root)"
