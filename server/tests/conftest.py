import os
import tempfile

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
