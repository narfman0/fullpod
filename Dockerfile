# syntax=docker/dockerfile:1.7
# Full Pod: one image runs the API + static client and the engine (one JVM,
# our XMage fork's seat host). Build: `make image` (podman). See docs/deploy-fly.md.
# The fork, branch fullpod, at the commit in engine/mage.pin, read from the
# build context so `fly deploy` and `make image` ship the same engine.
# --build-arg MAGE_PIN=<ref> overrides it (a branch tip, a test commit).
#
# Layer order is load-bearing: stages and steps are sorted by how often their
# inputs change, so a deploy only redoes what actually moved.
#   engine pin   -> maven build, engine tree        (rare)
#   ORACLE_REFRESH -> every Scryfall fetch: the oracle bulk and the two
#                   API-derived seeds (flavor names, token art) (rare, and deliberate)
#   server/uv.lock -> python dependency install     (occasional)
#   server/src   -> server venv, prewarm, card index (often)
#   web/         -> the client bundle               (most edits)
# The client bundle is therefore the LAST thing copied in: a TypeScript-only
# deploy must not re-import the 30k-card H2 database or re-download the bulk —
# and no deploy calls Scryfall's API unless ORACLE_REFRESH moved.
ARG MAGE_PIN=
# Scryfall republishes daily; nothing here refreshes on its own. Bump this (or
# `--build-arg ORACLE_REFRESH=<anything new>`; deploy.sh --refresh-cards does)
# to re-fetch the bulk and the API seeds together.
ARG ORACLE_REFRESH=2026-09-15

# ---------- 1. web client ----------
FROM docker.io/library/node:22-alpine AS web
WORKDIR /w
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# ---------- 2. the engine (our XMage fork @ pin, maven build of the seat host) ----------
FROM docker.io/library/maven:3.9-eclipse-temurin-25 AS engine
ARG MAGE_PIN
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/fullpod/engine
COPY engine/mage.pin ./mage.pin
RUN git clone --filter=blob:none --branch fullpod https://github.com/narfman0/mage mage \
 && git -C mage checkout -q "${MAGE_PIN:-$(cat mage.pin)}"
WORKDIR /opt/fullpod/engine/mage
# Build the seat host and what it needs, precompute its runtime classpath (no
# Maven in the image), copy only the jars it references into /opt/m2 (reactor
# jars are swapped for target/classes at runtime, so mage-sets.jar stays out),
# and build the card DB once so the first boot doesn't.
# javac forked out of the Maven JVM (mage-bench's setting): compiling the 32k
# card classes in-process ran the remote builder's Maven out of heap.
RUN --mount=type=cache,target=/root/.m2 \
    mvn -q -B -DskipTests -Dmaven.build.cache.enabled=false -Dmaven.compiler.fork=true install -pl Mage.Player.Seat -am \
 && (cd Mage.Player.Seat && mvn -q -B dependency:build-classpath -Dmdep.outputFile=target/classpath.txt) \
 && mkdir -p /opt/m2 \
 && tr ':' '\n' < Mage.Player.Seat/target/classpath.txt | grep '^/root/.m2/' | grep -v '/org/mage/' | sort -u \
      | while read -r j; do d="/opt/m2/${j#/root/.m2/}"; mkdir -p "$(dirname "$d")"; cp "$j" "$d"; done \
 && sed -i 's#/root/.m2/#/opt/m2/#g' Mage.Player.Seat/target/classpath.txt \
 && (cd Mage.Player.Seat && java --add-opens=java.base/java.io=ALL-UNNAMED -Xmx2g \
      -cp "target/classes:$(cat target/classpath.txt | sed 's#/opt/m2/#/root/.m2/#g')" mage.player.seat.SeatHost --scan-only)
# ---------- 2b. the shipped engine tree: sources, jars and tests dropped ----------
# The runtime needs target/classes + the card DB. The `engine` stage above keeps
# its Java sources so the runtime stage can bind-mount them and derive the
# implemented-card list with our own code (see `preprocess.py`).
FROM engine AS engine-slim
WORKDIR /opt/fullpod/engine/mage
RUN find . -type d -name src -not -path './src' -prune -exec rm -rf {} + \
 && find . -path '*/target/*' \( -name '*.jar' -o -name 'test-classes' -o -name 'generated-sources' -o -name 'generated-test-sources' -o -name 'maven-status' -o -name 'surefire-reports' \) -prune -exec rm -rf {} + \
 && rm -rf .git website tmp deploy Mage.Client Mage.Server.Console Mage.Verify Mage.Reports Mage.Tests

# ---------- 2c. Scryfall oracle bulk ----------
# Its own stage so no product code is in its cache key: ~200 MB of download and
# decompress that a TypeScript or Python edit has no business repeating. The
# card index bind-mounts it below, so the bulk never lands in a shipped layer.
# ORACLE_REFRESH (top of file) is the only thing that busts it.
FROM docker.io/library/python:3.12-slim-bookworm AS oracle
ARG ORACLE_REFRESH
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

# ---------- 2d. Scryfall API seeds: flavor names and token art ----------
# The two artifacts derived from Scryfall's search API rather than the bulk
# (tokens and multilingual flavor-name printings aren't in oracle-cards).
# Their own stage, keyed on ORACLE_REFRESH like the bulk, for the same reason
# the bulk has one: these change when a set releases, not when server code
# does — and the seed layer used to follow `COPY server/src`, so nearly
# every promotion re-walked ~22 pages of search from Fly's shared builder IP
# until one 429 (no retry) killed the build (twice on 2026-09-18). Only the
# generator's own modules are copied in (all stdlib — no venv needed), so a
# server edit elsewhere leaves this layer alone; an edit to the generator
# itself correctly rebuilds it.
FROM docker.io/library/python:3.12-slim-bookworm AS scryfall-seeds
ARG ORACLE_REFRESH
ENV ORACLE_REFRESH=$ORACLE_REFRESH
COPY server/src/fullpod_server/__init__.py server/src/fullpod_server/paths.py \
     server/src/fullpod_server/card_data.py server/src/fullpod_server/xmage_cards.py \
     server/src/fullpod_server/token_art.py server/src/fullpod_server/preprocess.py \
     /gen/fullpod_server/
RUN echo "scryfall seeds refresh key: $ORACLE_REFRESH" \
 && PYTHONPATH=/gen FULLPOD_HOME=/tmp/seedhome python -m fullpod_server.preprocess flavor-names --force \
      --out /seed/flavor-names.json \
 && PYTHONPATH=/gen FULLPOD_HOME=/tmp/seedhome python -m fullpod_server.preprocess token-art --force \
      --out /seed/token-art.json \
 && rm -rf /tmp/seedhome

# ---------- 3. runtime ----------
FROM docker.io/library/python:3.12-slim-bookworm
COPY --from=docker.io/library/eclipse-temurin:25-jre /opt/java/openjdk /opt/java/openjdk
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV JAVA_HOME=/opt/java/openjdk PATH=/opt/java/openjdk/bin:/usr/local/bin:/usr/bin:/bin PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/fullpod
# The pin next to the checkout: engine_pin() reads it (the slim stage has no
# .git), and every game record and /api/status carry it — a resume needs it.
COPY engine/mage.pin /opt/fullpod/engine/mage.pin
COPY --from=engine-slim /opt/fullpod/engine/mage /opt/fullpod/engine/mage
COPY --from=engine-slim /opt/m2 /opt/m2
# Server deps first, keyed on the lockfile alone (--no-install-project), so an
# edit under server/src reinstalls only our own package on the next line.
COPY server/pyproject.toml server/uv.lock server/README.md /opt/fullpod/server/
RUN --mount=type=cache,target=/root/.cache/uv \
    cd server && UV_LINK_MODE=copy uv sync --frozen --no-dev --extra postgres --no-install-project -q
COPY server/src /opt/fullpod/server/src
# The bundled precons (server/data/precons) ship with the package.
COPY server/data /opt/fullpod/server/data
RUN --mount=type=cache,target=/root/.cache/uv \
    cd server && UV_LINK_MODE=copy uv sync --frozen --no-dev --extra postgres -q
# ---- derived data: one generator per artifact, all of it `preprocess.py` ----
# Engine card list: bind-mount the unstripped engine stage and run the real
# derivation (escaped quotes, hidden lists) rather than re-implementing it here.
RUN --mount=type=bind,from=engine,source=/opt/fullpod/engine/mage,target=/mnt/mage \
    mkdir -p /opt/fullpod/seed \
 && FULLPOD_HOME=/tmp/seedhome FULLPOD_MAGE_ROOT=/mnt/mage \
    server/.venv/bin/python -m fullpod_server.preprocess engine-cards --force \
      --out /opt/fullpod/seed/xmage-cards.txt
# The API-derived seeds (flavor-name aliases, token art) come from the
# `scryfall-seeds` stage with their manifests — no network here.
COPY --from=scryfall-seeds /seed/ /opt/fullpod/seed/
# The card index from the oracle bulk bind-mounted off the `oracle` stage, plus
# the alias file above: read-only at runtime, not committed to the repo.
RUN --mount=type=bind,from=oracle,source=/oracle,target=/oracle \
    FULLPOD_HOME=/tmp/seedhome FULLPOD_FLAVOR_NAMES=/opt/fullpod/seed/flavor-names.json \
    server/.venv/bin/python -m fullpod_server.preprocess card-index --force \
      --oracle /oracle/oracle.jsonl --out /opt/fullpod/seed/cards.sqlite3 \
 && rm -rf /tmp/seedhome
# LAST: the client bundle changes on nearly every deploy, and nothing above
# reads it. Keeping it here is what makes a TypeScript-only build a web
# rebuild plus this one small COPY.
COPY --from=web /w/dist /opt/fullpod/web/dist
# Release notes for the lobby's "what's new" pip (docs/changelog.md): tiny,
# so it doesn't need the cache-order care above — `paths.repo_root()`
# resolves to /opt/fullpod here, same as in a dev checkout.
COPY CHANGELOG.md /opt/fullpod/CHANGELOG.md
# What is on the box: deploy.sh passes the commit (plus -dirty when the tree
# wasn't clean); /api/status reports it. Last, so it never busts a cached layer.
ARG GIT_SHA=
ENV FULLPOD_GIT_SHA=$GIT_SHA
ENV FULLPOD_HOME=/data \
    FULLPOD_SEAT_M2=/opt/m2 \
    FULLPOD_CARD_DB=/opt/fullpod/seed/cards.sqlite3 \
    FULLPOD_XMAGE_CARDS=/opt/fullpod/seed/xmage-cards.txt \
    FULLPOD_FLAVOR_NAMES=/opt/fullpod/seed/flavor-names.json \
    FULLPOD_TOKEN_ART=/opt/fullpod/seed/token-art.json
EXPOSE 8484
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s CMD curl -fsS http://127.0.0.1:8484/healthz || exit 1
CMD ["/opt/fullpod/server/.venv/bin/uvicorn", "fullpod_server.app:app", "--host", "0.0.0.0", "--port", "8484"]
