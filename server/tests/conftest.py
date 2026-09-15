import os
import tempfile
from pathlib import Path

# Tests never boot the real XMage engine JVM (create_app(engine=False) with the
# scripted driver) and never touch the developer's real ~/.fullpod.
_HOME = tempfile.mkdtemp(prefix="fullpod-tests-")
os.environ.setdefault("FULLPOD_HOME", _HOME)
os.environ.setdefault("FULLPOD_DB_URL", f"sqlite:///{_HOME}/fullpod.sqlite3")
# LLM features are on iff a key is configured; tests never call the API, so any value does.
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")
# Auth is always on: the owner account is required to start; cookies are signed with this.
os.environ.setdefault("FULLPOD_OWNER_EMAIL", "owner@example.com")
os.environ.setdefault("FULLPOD_SECRET", "test-secret")

# The bundled precons live in the engine checkout (engine/mage-bench — a 25 GB
# gitignored clone), and a few tests need at least one to exist. Point the whole
# suite at a two-deck fixture instead: it runs on a machine that has never built
# the engine (CI), and it doesn't drift when the checkout's decks change.
os.environ.setdefault("FULLPOD_MAGE_ROOT", str(Path(__file__).parent / "data" / "mage-root"))
