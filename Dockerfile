# syntax=docker/dockerfile:1.7
# Full Pod: one image runs the API + static client, the XMage engine, Xvfb,
# and the warm pool. Build: `make image` (podman). See docs/deploy-fly.md.
# Our mage-bench fork, branch fullpod, at the commit in engine/mage-bench.pin,
# read from the build context so `fly deploy` and `make image` ship the same
# engine. --build-arg MAGE_PIN=<ref> overrides it (a branch tip, a test commit).
#
# Layer order is load-bearing: stages and steps are sorted by how often their
# inputs change, so a deploy only redoes what actually moved.
#   engine pin   -> maven build, engine tree        (rare)
#   ORACLE_REFRESH -> Scryfall oracle bulk download (rare, and deliberate)
#   server/uv.lock -> python dependency install     (occasional)
#   server/src   -> server venv, prewarm, seeds     (often)
#   web/         -> the client bundle               (most edits)
# The client bundle is therefore the LAST thing copied in: a TypeScript-only
# deploy must not re-import the 30k-card H2 database or re-download the bulk.
ARG MAGE_PIN=

# ---------- 1. web client ----------
FROM docker.io/library/node:22-alpine AS web
WORKDIR /w
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# ---------- 2. XMage engine (clone @ pin + our patch + maven build) ----------
FROM docker.io/library/maven:3.9-eclipse-temurin-25 AS engine
ARG MAGE_PIN
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/fullpod/engine
COPY engine/mage-bench.pin ./mage-bench.pin
RUN git clone --filter=blob:none --branch fullpod https://github.com/narfman0/mage-bench mage-bench \
 && git -C mage-bench checkout -q "${MAGE_PIN:-$(cat mage-bench.pin)}"
WORKDIR /opt/fullpod/engine/mage-bench
# Build everything, precompute the three runtime classpaths (no Maven in the
# image), and copy only the jars they reference into /opt/m2. Reactor jars
# are swapped for target/classes at runtime, so the 240 MB mage-sets.jar is
# left out.
RUN --mount=type=cache,target=/root/.m2 \
    mvn -q -B -DskipTests install \
 && for m in Mage.Server Mage.Client.Observer Mage.Client.Bridge; do \
      (cd "$m" && mvn -q -B dependency:build-classpath -Dmdep.outputFile=target/classpath.txt); \
    done \
 && mkdir -p /opt/m2 \
 && cat Mage.Server/target/classpath.txt Mage.Client.Observer/target/classpath.txt Mage.Client.Bridge/target/classpath.txt \
      | tr ':' '\n' | grep '^/root/.m2/' | grep -v '/org/mage/mage-sets/' | sort -u \
      | while read -r j; do d="/opt/m2/${j#/root/.m2/}"; mkdir -p "$(dirname "$d")"; cp "$j" "$d"; done \
 && sed -i 's#/root/.m2/#/opt/m2/#g' Mage.Server/target/classpath.txt Mage.Client.Observer/target/classpath.txt Mage.Client.Bridge/target/classpath.txt
# ---------- 2b. the shipped engine tree: sources, jars and tests dropped ----------
# The runtime needs target/classes + config + data. The `engine` stage above
# keeps its Java sources so the runtime stage can bind-mount them and derive the
# implemented-card list with our own code (see `preprocess.py`) — deriving it
# here, with a shell grep, is what silently dropped `Henzie "Toolbox" Torre`.
FROM engine AS engine-slim
WORKDIR /opt/fullpod/engine/mage-bench
RUN find . -type d -name src -not -path './src' -prune -exec rm -rf {} + \
 && find . -path '*/target/*' \( -name '*.jar' -o -name 'test-classes' -o -name 'generated-sources' -o -name 'generated-test-sources' -o -name 'maven-status' -o -name 'maven-archiver' \) -prune -exec rm -rf {} + \
 && rm -rf .git website tmp deploy

# ---------- 2c. Scryfall oracle bulk ----------
# Its own stage so no product code is in its cache key: ~200 MB of download and
# decompress that a TypeScript or Python edit has no business repeating. The
# card index bind-mounts it below, so the bulk never lands in a shipped layer.
# Scryfall republishes daily; change ORACLE_REFRESH to pull a fresher one
# (`--build-arg ORACLE_REFRESH=2026-10-01`, or bump the default here).
FROM docker.io/library/python:3.12-slim-bookworm AS oracle
ARG ORACLE_REFRESH=2026-09-15
ENV ORACLE_REFRESH=$ORACLE_REFRESH
WORKDIR /oracle
RUN python3 - <<'PY'
import gzip, json, os, shutil, urllib.request

UA = "fullpod/0.1 (+https://github.com/narfman0/fullpod)"
print("oracle refresh key:", os.environ.get("ORACLE_REFRESH"), flush=True)


def get(url, accept="*/*"):
    # Scryfall 400s a request without both headers (same pair `preprocess.py` sends).
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    return urllib.request.urlopen(req, timeout=120)


meta = json.load(get("https://api.scryfall.com/bulk-data", "application/json"))
url = next(d["jsonl_download_uri"] for d in meta["data"] if d["type"] == "oracle_cards")
print("downloading:", url, flush=True)
with get(url) as r, open("/oracle/oracle.dl", "wb") as f:
    shutil.copyfileobj(r, f)
with open("/oracle/oracle.dl", "rb") as f:
    gzipped = f.read(2) == b"\x1f\x8b"
opener = gzip.open if gzipped else open
with opener("/oracle/oracle.dl", "rb") as src, open("/oracle/oracle.jsonl", "wb") as dst:
    shutil.copyfileobj(src, dst)
os.remove("/oracle/oracle.dl")
rows = sum(1 for _ in open("/oracle/oracle.jsonl", "rb"))
print(f"oracle bulk: {rows} lines, gzipped={gzipped}", flush=True)
assert rows > 20000, f"oracle bulk looks truncated: {rows} lines"
PY

# ---------- 3. runtime ----------
FROM docker.io/library/python:3.12-slim-bookworm
COPY --from=docker.io/library/eclipse-temurin:25-jre /opt/java/openjdk /opt/java/openjdk
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV JAVA_HOME=/opt/java/openjdk PATH=/opt/java/openjdk/bin:/usr/local/bin:/usr/bin:/bin PYTHONUNBUFFERED=1
# Xvfb + the X libs/fonts Swing needs (the observer is a Swing client).
RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb fonts-dejavu-core libxext6 libxrender1 libxtst6 libxi6 libfreetype6 libfontconfig1 curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/fullpod
# The pin next to the checkout: engine_pin() reads it (the slim stage has no
# .git), and every game record and /api/status carry it — a resume needs it.
COPY engine/mage-bench.pin /opt/fullpod/engine/mage-bench.pin
COPY --from=engine-slim /opt/fullpod/engine/mage-bench /opt/fullpod/engine/mage-bench
COPY --from=engine-slim /opt/m2 /opt/m2
# Python: the pilot harness venv (engine/mage-bench/.venv) and the server venv.
RUN --mount=type=cache,target=/root/.cache/uv \
    cd engine/mage-bench && UV_LINK_MODE=copy uv sync --frozen --no-dev -q
# Server deps first, keyed on the lockfile alone (--no-install-project), so an
# edit under server/src reinstalls only our own package on the next line.
COPY server/pyproject.toml server/uv.lock server/README.md /opt/fullpod/server/
RUN --mount=type=cache,target=/root/.cache/uv \
    cd server && UV_LINK_MODE=copy uv sync --frozen --no-dev --extra postgres --no-install-project -q
COPY server/src /opt/fullpod/server/src
RUN --mount=type=cache,target=/root/.cache/uv \
    cd server && UV_LINK_MODE=copy uv sync --frozen --no-dev --extra postgres -q
# Pre-warm the engine's H2 card database with our own launcher (reactor
# classes on the classpath, a free port, Xvfb): otherwise every cold start
# pays ~a minute of card import. The DB lands in Mage.Server/db inside the
# image; the throwaway FULLPOD_HOME is discarded.
RUN FULLPOD_HOME=/tmp/seedhome server/.venv/bin/python -m fullpod_server.prewarm \
 && rm -rf /tmp/seedhome
# ---- derived data: one generator per artifact, all of it `preprocess.py` ----
# Engine card list: bind-mount the unstripped engine stage and run the real
# derivation (escaped quotes, hidden lists) rather than re-implementing it here.
RUN --mount=type=bind,from=engine,source=/opt/fullpod/engine/mage-bench,target=/mnt/mage \
    mkdir -p /opt/fullpod/seed \
 && FULLPOD_HOME=/tmp/seedhome FULLPOD_MAGE_ROOT=/mnt/mage \
    server/.venv/bin/python -m fullpod_server.preprocess engine-cards --force \
      --out /opt/fullpod/seed/xmage-cards.txt
# Flavor-name aliases (~550 Scryfall printings, 4 API calls) and the card index
# from the oracle bulk bind-mounted off the `oracle` stage: both read-only at
# runtime, neither committed to the repo.
RUN --mount=type=bind,from=oracle,source=/oracle,target=/oracle \
    FULLPOD_HOME=/tmp/seedhome server/.venv/bin/python -m fullpod_server.preprocess flavor-names --force \
      --out /opt/fullpod/seed/flavor-names.json \
 && FULLPOD_HOME=/tmp/seedhome FULLPOD_FLAVOR_NAMES=/opt/fullpod/seed/flavor-names.json \
    server/.venv/bin/python -m fullpod_server.preprocess card-index --force \
      --oracle /oracle/oracle.jsonl --out /opt/fullpod/seed/cards.sqlite3 \
 && rm -rf /tmp/seedhome
# LAST: the client bundle changes on nearly every deploy, and nothing above
# reads it. Keeping it here is what makes a TypeScript-only build a web
# rebuild plus this one small COPY.
COPY --from=web /w/dist /opt/fullpod/web/dist
# What is on the box: deploy.sh passes the commit (plus -dirty when the tree
# wasn't clean); /api/status reports it. Last, so it never busts a cached layer.
ARG GIT_SHA=
ENV FULLPOD_GIT_SHA=$GIT_SHA
ENV FULLPOD_HOME=/data \
    FULLPOD_CARD_DB=/opt/fullpod/seed/cards.sqlite3 \
    FULLPOD_XMAGE_CARDS=/opt/fullpod/seed/xmage-cards.txt \
    FULLPOD_FLAVOR_NAMES=/opt/fullpod/seed/flavor-names.json
EXPOSE 8484
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s CMD curl -fsS http://127.0.0.1:8484/healthz || exit 1
CMD ["/opt/fullpod/server/.venv/bin/uvicorn", "fullpod_server.app:app", "--host", "0.0.0.0", "--port", "8484"]
