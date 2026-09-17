"""`python -m fullpod_server.openapi` prints the app's OpenAPI document —
the source `make types` generates the client's `web/src/types/openapi.d.ts`
from. Built from an engine-less app under a throwaway home, so it runs on
a fresh checkout and in CI with nothing configured."""

from __future__ import annotations

import json
import os
import sys
import tempfile


def document() -> dict:
    with tempfile.TemporaryDirectory() as home:
        os.environ.setdefault("FULLPOD_HOME", home)
        os.environ.setdefault("FULLPOD_OWNER_EMAIL", "owner@example.invalid")
        from fullpod_server.app import create_app

        return create_app(engine=False).openapi()


if __name__ == "__main__":
    json.dump(document(), sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
