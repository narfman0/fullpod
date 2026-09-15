import os
import tempfile

# Demo-mode tests must never boot the real XMage engine JVM, and must never
# touch the developer's real ~/.fullpod (document store, legacy files).
os.environ.setdefault("FULLPOD_START_ENGINE", "0")
os.environ.setdefault("FULLPOD_ORPHAN_SWEEP", "0")
_HOME = tempfile.mkdtemp(prefix="fullpod-tests-")
os.environ.setdefault("FULLPOD_HOME", _HOME)
os.environ.setdefault("FULLPOD_DB_URL", f"sqlite:///{_HOME}/fullpod.sqlite3")
