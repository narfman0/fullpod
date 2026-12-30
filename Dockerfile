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
#   fullpod-oracle:latest -> the card data image; re-resolved every build,
#                   moves when the oracle workflow publishes (weekly)
#   server/uv.lock -> python dependency install     (occasional)
#   server/src   -> server venv, prewarm, card index (often)
#   web/         -> the client bundle               (most edits)
# The client bundle is therefore the LAST thing copied in: a TypeScript-only
# deploy must not re-import the 30k-card H2 database or rebuild the card index.
# Nothing in this file talks to Scryfall: the bulk and the seeds derived from
# it arrive as an image (Dockerfile.oracle, docs/derived-data.md).
ARG MAGE_PIN=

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
# card classes in-process ran the remote builder's Maven out of heap. The fork
# gets an explicit heap, not the JVM default of a quarter of whatever the
# builder presents: Mage.Sets fails at 512m and compiles cleanly from 1536m
# (docs/deploy-fly.md §4). maxmem is megabytes — a `g` suffix is silently
# ignored. The first lines say what the builder presented, for the log.
# A seat module whose parent version lags XMage's builds against stale cached
# jars and dies at runtime (engine/setup-engine.sh says more): refuse it.
RUN root_v="$(sed -n 's#^    <version>\(.*\)</version>#\1#p' pom.xml | head -1)" \
 && seat_v="$(sed -n 's#^        <version>\(.*\)</version>#\1#p' Mage.Player.Seat/pom.xml | head -1)" \
 && [ "$root_v" = "$seat_v" ] || { echo "Mage.Player.Seat's parent is $seat_v but XMage is $root_v"; exit 1; }
RUN --mount=type=cache,target=/root/.m2 \
    grep -E '^Mem(Total|Available):' /proc/meminfo; cat /sys/fs/cgroup/memory.max 2>/dev/null || true; \
    mvn -q -B -DskipTests -Dmaven.build.cache.enabled=false -Dmaven.compiler.fork=true -Dmaven.compiler.maxmem=1536m install -pl Mage.Player.Seat -am \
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

# ---------- 2c. card data: ghcr.io/narfman0/fullpod-oracle ----------
# Scryfall's default_cards bulk at /oracle and the seeds derived from it that
# don't depend on server code (flavor names, token art) at /seed, built by
# Dockerfile.oracle on the oracle workflow's schedule. `latest` is re-resolved
# against the registry on every build (BuildKit does; `make image` passes
# --pull=newer so podman does too), and a new snapshot busts only the two
# layers below that read from it. The bulk is bind-mounted, never shipped.
FROM ghcr.io/narfman0/fullpod-oracle:latest AS oracle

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
# The bundled registries — precons and golden decks (server/data) — ship
# with the package; both are committed files, never build outputs.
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
# The code-independent seeds (flavor-name aliases, token art) and their
# manifests, straight from the data image.
COPY --from=oracle /seed/ /opt/fullpod/seed/
# The card index — every card and every English printing — from the bulk
# bind-mounted off the data image, plus the alias file above. Built here, not
# there, because its schema is this code's (card_data.SCHEMA_VERSION).
RUN --mount=type=bind,from=oracle,source=/oracle,target=/oracle \
    FULLPOD_HOME=/tmp/seedhome FULLPOD_FLAVOR_NAMES=/opt/fullpod/seed/flavor-names.json \
    server/.venv/bin/python -m fullpod_server.preprocess card-index --force \
      --bulk /oracle/default-cards.jsonl --out /opt/fullpod/seed/cards.sqlite3 \
 && rm -rf /tmp/seedhome
# The one check that spans two artifacts, and the only place they meet: every
# card the engine implements resolves in the card index. The pin and the card
# data move independently, so an engine that implements a set this snapshot
# predates would otherwise reach a player as names that resolve nowhere. The
# engine sources come back for it — classifying XMage's own unofficial and
# Arena-only sets needs them, and --strict refuses to pass without them. A
# card only a set not yet out implements is named and waited for. The
# counts go into the engine list's manifest and out on /api/status.
RUN --mount=type=bind,from=engine,source=/opt/fullpod/engine/mage,target=/mnt/mage \
    FULLPOD_HOME=/tmp/seedhome FULLPOD_MAGE_ROOT=/mnt/mage \
    FULLPOD_XMAGE_CARDS=/opt/fullpod/seed/xmage-cards.txt \
    FULLPOD_CARD_DB=/opt/fullpod/seed/cards.sqlite3 \
    FULLPOD_FLAVOR_NAMES=/opt/fullpod/seed/flavor-names.json \
    server/.venv/bin/python -m fullpod_server.preprocess coverage --strict \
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
# Websocket frames are capped at what the client ever sends, with headroom
# (`routes/game_socket.WS_MAX_BYTES`, #122); the default is 16 MiB.
CMD ["/opt/fullpod/server/.venv/bin/uvicorn", "fullpod_server.app:app", "--host", "0.0.0.0", "--port", "8484", "--ws-max-size", "65536", "--ws-max-queue", "4"]
