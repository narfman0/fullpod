"""Boot the shared XMage engine once and stop it, so its H2 card database is
generated (Mage.Server/db/). Used at image build time: a cold container
would otherwise spend ~a minute importing 30k cards on every start.

    FULLPOD_HOME=/tmp/seedhome FULLPOD_WARM_POOL=0 python -m fullpod_server.prewarm
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

from fullpod_server.paths import under
from fullpod_server.xmage_launch import MAGE_ROOT, XMageServer


async def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    server = XMageServer(data_dir=under("FULLPOD_ENGINE_DIR", "engine"))
    await server.start()
    await server.stop()
    db = MAGE_ROOT / "Mage.Server" / "db" / "cards.h2.mv.db"
    size = db.stat().st_size if db.exists() else 0
    print(f"card db: {db} ({size / 1e6:.1f} MB)")
    return 0 if size > 10_000_000 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
