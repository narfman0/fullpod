import os

# Demo-mode tests must never boot the real XMage engine JVM.
os.environ.setdefault("FULLPOD_START_ENGINE", "0")
