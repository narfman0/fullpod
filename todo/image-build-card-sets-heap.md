# The image build gives javac an explicit heap for the card sets, so a pin bump doesn't fail on whatever memory the shared builder has that day

The 2026-09-26 promotion (aa70d20, pin/2026-09-26b) failed in "Deploy
and wait for healthy": the Fly remote builder's forked javac ran out of
heap compiling `Mage.Sets` (`java.lang.OutOfMemoryError: Java heap space`,
twice — the builder retried the layer), deploy-dev run 36242792943. A
plain re-run of the failed job passed six minutes later with no change.

The engine layer only rebuilds on an engine pin bump, which is when this
can bite. `Dockerfile` forks javac out of the Maven JVM
(`-Dmaven.compiler.fork=true`, 385e115, for the same OOM in-process) but
sets no `maxmem`, and neither does the fork's pom, so the forked javac
takes the JVM default: a quarter of whatever memory the shared Depot
builder presents. That varies run to run.

## What to do

- Find what the builder presents (`RUN free -m; java -XX:+PrintFlagsFinal
  -version | grep MaxHeapSize` in a throwaway `--build-only` run, or the
  cold-build workflow) and what javac actually needs for `Mage.Sets` (a
  local build with `-Dmaven.compiler.maxmem=` stepped down until it fails).
- Set `-Dmaven.compiler.maxmem=<that plus margin>` on the `mvn install` in
  the engine stage, below what the builder has so an over-ask can't turn a
  heap error into an OOM kill. Record the numbers in `docs/deploy-fly.md`
  next to the fork note.
- Prove it with `cold-build.yml` by hand (a `--no-cache` build is the only
  one that recompiles the card sets).
