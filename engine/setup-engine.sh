#!/usr/bin/env bash
# Fresh-clone setup for the engine: clone our XMage fork (narfman0/mage,
# branch fullpod) at the commit in engine/mage.pin and build the modules the
# seat host needs into the engine's own Maven repo (~/.m2-fullpod-engine, so
# it never clobbers another XMage build on the box with the same
# org.mage:*:1.4.61 coordinates). Idempotent: re-running only re-checks-out
# when HEAD differs from the pin, and Maven skips what is built.
#
#   engine/setup-engine.sh            # clone/checkout + build (~10 min the first time: Mage.Sets)
#   engine/setup-engine.sh --no-build # clone/checkout only
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
MAGE="$HERE/mage"
# SSH, like the product repo: every engine change is pushed back from this
# clone, and an HTTPS remote stalls on a credential prompt (owner decision,
# 2026-09-18). CI and the image build read the fork over HTTPS instead — they
# have no SSH key and never push from there, so they set FULLPOD_ENGINE_REMOTE.
UPSTREAM="${FULLPOD_ENGINE_REMOTE:-git@github.com:narfman0/mage.git}"
PIN="$(cat "$HERE/mage.pin")"
M2="${FULLPOD_SEAT_M2:-$HOME/.m2-fullpod-engine/repository}"
export PATH="$ROOT/tools/maven/bin:$HOME/.local/bin:$PATH"

command -v javac >/dev/null || { echo "need a JDK 21+: sudo dnf install java-25-openjdk-devel"; exit 1; }
[ -x "$ROOT/tools/maven/bin/mvn" ] || {
  echo "Installing Maven into tools/maven"
  mkdir -p "$ROOT/tools" && cd "$ROOT/tools"
  curl -sSL -o maven.tgz https://dlcdn.apache.org/maven/maven-3/3.9.16/binaries/apache-maven-3.9.16-bin.tar.gz
  tar xzf maven.tgz && rm maven.tgz && mv apache-maven-3.9.16 maven
}

if [ ! -d "$MAGE/.git" ]; then
  # Upstream's history is 2 GB; the blob filter fetches what the checkout needs.
  git clone --filter=blob:none --branch fullpod "$UPSTREAM" "$MAGE"
fi
# A clone from before the switch to SSH keeps working and pushes without a prompt.
# Only when it differs: the agent workflow builds with the clone's .git
# read-only (.github/agent/contain.sh).
[ "$(git -C "$MAGE" remote get-url origin)" = "$UPSTREAM" ] || git -C "$MAGE" remote set-url origin "$UPSTREAM"
if [ "$(git -C "$MAGE" rev-parse HEAD)" != "$PIN" ]; then
  echo "Checking out engine $PIN"
  git -C "$MAGE" fetch -q origin
  git -C "$MAGE" checkout -q "$PIN"
fi
[ -f "$ROOT/.env" ] || echo "NOTE: put ANTHROPIC_API_KEY=... in $ROOT/.env for LLM opponents"
[ "${1:-}" = "--no-build" ] && exit 0
cd "$MAGE"
# Our seat module names XMage's version as its parent; a refresh that moves
# upstream to a new version and leaves ours behind still builds — against
# whatever old org.mage jars the Maven repo holds — and fails only at runtime
# (the 1.4.62 refresh, 2026-10-05). Refuse that here.
root_v="$(sed -n 's#^    <version>\(.*\)</version>#\1#p' pom.xml | head -1)"
seat_v="$(sed -n 's#^        <version>\(.*\)</version>#\1#p' Mage.Player.Seat/pom.xml | head -1)"
[ "$root_v" = "$seat_v" ] || { echo "Mage.Player.Seat's parent is $seat_v but XMage is $root_v: bump it in the fork"; exit 1; }
# Mage.Sets is one module of ~45,000 classes: javac and then the jar plugin
# hold all of it in this JVM, whose default heap is a quarter of the machine's
# RAM. On a runner that was too little to assemble the jar once XMage 1.4.63
# added 335 cards ("Java heap space" in maven-jar-plugin, browser-checks,
# 2026-11-26). A caller's own MAVEN_OPTS wins.
export MAVEN_OPTS="${MAVEN_OPTS:--Xmx4g}"
mvn -q -B -Dmaven.repo.local="$M2" -DskipTests -Dmaven.build.cache.enabled=false install -pl Mage.Player.Seat -am
(cd Mage.Player.Seat && mvn -q -B -Dmaven.repo.local="$M2" dependency:build-classpath -Dmdep.outputFile=target/classpath.txt)
# The card DB (15 s once) so the first `make server` is quick.
(cd "$ROOT/server" && uv run python -m fullpod_server.prewarm)
echo "Engine ready. Run: make server (from repo root)"
