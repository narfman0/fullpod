# Faster engine boot: AppCDS / CRaC for the 5 s start

The seat engine is ready in ~5 s locally and 20 s on a cold wake on Fly
(2026-09-17, `docs/rearch.md` §11; the target was ≤ 30 s). Next step when
boot time becomes the complaint: AppCDS or CRaC for the JVM start and the
card DB load. Profile the container start first (the dev box is faster
than Fly's shared CPU). Rust host: revisit only once the seam is a socket
protocol and this is still too slow.
