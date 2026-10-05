import os
import tempfile
from pathlib import Path

import pytest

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
# No cap on concurrent games, per box or per person: the scripted driver
# holds no heap (the caps have their own tests).
os.environ.setdefault("FULLPOD_MAX_GAMES", "0")
os.environ.setdefault("FULLPOD_USER_MAX_GAMES", "0")
os.environ.setdefault("FULLPOD_USER_GAMES_PER_HOUR", "0")

# The implemented-card list derives from the engine checkout (engine/mage, a
# large gitignored clone). Point the suite at a small fixture tree instead: it
# runs on a machine that has never built the engine (CI), and it doesn't drift
# when the checkout changes.
os.environ.setdefault("FULLPOD_MAGE_ROOT", str(Path(__file__).parent / "data" / "mage-root"))


@pytest.fixture(autouse=True)
def _no_reports():
    """Problem reports are documents in the one store every test shares, and
    their tests count rows: each test starts with none, and with the
    one-time import of the old report files not yet done."""
    from fullpod_server import reports as rp
    from fullpod_server.storage import default_store

    store = default_store()
    for collection in (rp.COLLECTION, rp.CAPTURES):
        for doc in store.list(collection):
            store.delete(collection, doc["id"])
    store.delete(*rp.IMPORTED)


@pytest.fixture(autouse=True)
def _fresh_games_index():
    """Every test's games are its own: the suite shares one document store,
    and the `games` index in it would otherwise list an earlier test's games
    (whose directories were another test's tmp_path)."""
    from fullpod_server.games_index import COLLECTION
    from fullpod_server.storage import default_store

    store = default_store()
    for doc in store.list(COLLECTION):
        store.delete(COLLECTION, doc["game_id"])
    yield
