# syntax=docker/dockerfile:1.7
# Full Pod: one image runs the API + static client, the XMage engine, Xvfb,
# and the warm pool. Build: `make image` (podman). See docs/deploy-fly.md.
# Our mage-bench fork, branch fullpod, at the commit in engine/mage-bench.pin,
# read from the build context so `fly deploy` and `make image` ship the same
# engine. --build-arg MAGE_PIN=<ref> overrides it (a branch tip, a test commit).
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
COPY --from=engine-slim /opt/fullpod/engine/mage-bench /opt/fullpod/engine/mage-bench
COPY --from=engine-slim /opt/m2 /opt/m2
# Python: the pilot harness venv (engine/mage-bench/.venv) and the server venv.
RUN cd engine/mage-bench && uv sync --frozen --no-dev -q
COPY server/pyproject.toml server/uv.lock server/README.md /opt/fullpod/server/
COPY server/src /opt/fullpod/server/src
RUN cd server && uv sync --frozen --no-dev --extra postgres -q
COPY --from=web /w/dist /opt/fullpod/web/dist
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
# Flavor-name aliases (~550 Scryfall printings) and the card index from the
# oracle bulk: both read-only at runtime, neither committed to the repo.
RUN FULLPOD_HOME=/tmp/seedhome server/.venv/bin/python -m fullpod_server.preprocess flavor-names --force \
      --out /opt/fullpod/seed/flavor-names.json \
 && url="$(curl -fsS -A 'fullpod/0.1 (+https://github.com/narfman0/fullpod)' https://api.scryfall.com/bulk-data \
        | python3 -c 'import json,sys; print(next(d["jsonl_download_uri"] for d in json.load(sys.stdin)["data"] if d["type"]=="oracle_cards"))')" \
 && curl -fsSL -A 'fullpod/0.1 (+https://github.com/narfman0/fullpod)' "$url" -o /tmp/oracle.dl \
 && (gunzip -c /tmp/oracle.dl > /tmp/oracle.jsonl 2>/dev/null || mv /tmp/oracle.dl /tmp/oracle.jsonl) && rm -f /tmp/oracle.dl \
 && wc -l /tmp/oracle.jsonl \
 && FULLPOD_HOME=/tmp/seedhome FULLPOD_FLAVOR_NAMES=/opt/fullpod/seed/flavor-names.json \
    server/.venv/bin/python -m fullpod_server.preprocess card-index --force \
      --oracle /tmp/oracle.jsonl --out /opt/fullpod/seed/cards.sqlite3 \
 && rm -rf /tmp/oracle.jsonl /tmp/seedhome
ENV FULLPOD_HOME=/data \
    FULLPOD_CARD_DB=/opt/fullpod/seed/cards.sqlite3 \
    FULLPOD_XMAGE_CARDS=/opt/fullpod/seed/xmage-cards.txt \
    FULLPOD_FLAVOR_NAMES=/opt/fullpod/seed/flavor-names.json
EXPOSE 8484
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s CMD curl -fsS http://127.0.0.1:8484/healthz || exit 1
CMD ["/opt/fullpod/server/.venv/bin/uvicorn", "fullpod_server.app:app", "--host", "0.0.0.0", "--port", "8484"]
