"""Build the engine's H2 card database once (image build time): a cold
container would otherwise spend ~15 s importing 30k cards on its first start.
The DB lands in Mage.Player.Seat/db inside the checkout; the engine copies it
into FULLPOD_HOME/engine/seat/db on every boot (`seat_engine.seed_card_db`).

    python -m fullpod_server.prewarm
"""

from __future__ import annotations

import subprocess
import sys

from fullpod_server.seat_engine import HEAP_SEAT, JVM_OPENS, MAIN_CLASS, SEAT_MODULE, SEAT_ROOT, seat_classpath


def main() -> int:
    module_dir = SEAT_ROOT / SEAT_MODULE
    cmd = ["java", JVM_OPENS, f"-Xmx{HEAP_SEAT}", "-cp", seat_classpath(), MAIN_CLASS, "--scan-only"]
    result = subprocess.run(cmd, cwd=module_dir, check=False)
    db = module_dir / "db" / "cards.h2.mv.db"
    size = db.stat().st_size if db.exists() else 0
    print(f"card db: {db} ({size / 1e6:.1f} MB)", file=sys.stderr)
    return 0 if result.returncode == 0 and size > 10_000_000 else 1


if __name__ == "__main__":
    sys.exit(main())
