# Pods: four humans on Fly, measured

Locally a 4-human start is 13 s to turn 3; on the shared-CPU box it will
be slower and heavier. Run `client.py pod` with three guest tokens against
dev once and read the numbers before deciding whether the box grows. (The
per-seat figures in the original note — server 1 GB + observer 1.5 GB +
4 × 512 MB — were the bridge engine's; the seat engine is one JVM,
`docs/engine.md`, so re-measure rather than extrapolate.)
