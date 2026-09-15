# syntax=docker/dockerfile:1.7
# Full Pod: one image runs the API + static client, the XMage engine, Xvfb,
# and the warm pool. Build: `make image` (podman). See docs/deploy-fly.md.
ARG MAGE_PIN=b81453e887e7935b1162ef3cbc7dd2485a3303a6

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
WORKDIR /opt/fullpod/spike
RUN git clone --filter=blob:none https://github.com/GregorStocks/mage-bench mage-bench \
 && git -C mage-bench checkout -q "$MAGE_PIN"
COPY spike/patches/mage-bench.patch /tmp/mage-bench.patch
RUN git -C mage-bench apply /tmp/mage-bench.patch
WORKDIR /opt/fullpod/spike/mage-bench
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
# Pre-warm the server's H2 card database (a minute of import on first boot
# otherwise) by booting it once until it listens, then stopping it.
RUN cd Mage.Server \
 && (java --add-opens=java.base/java.io=ALL-UNNAMED -Xmx1024m -cp "target/classes:$(cat target/classpath.txt)" mage.server.Main & echo $! > /tmp/srv.pid; \
     for i in $(seq 1 240); do (exec 3<>/dev/tcp/127.0.0.1/17171) 2>/dev/null && break; sleep 1; done; \
     kill "$(cat /tmp/srv.pid)"; sleep 3; kill -9 "$(cat /tmp/srv.pid)" 2>/dev/null; true) \
 && ls -la db/ && test -s db/cards.h2.mv.db
# Seed assets the server would otherwise derive from sources, then drop the
# sources, jars and tests: the runtime needs target/classes + config + data.
RUN mkdir -p /opt/fullpod/seed \
 && grep -rhoP 'SetCardInfo\("\K[^"]+' Mage.Sets/src/mage/sets/ | sort -u > /opt/fullpod/seed/xmage-cards.txt \
 && wc -l /opt/fullpod/seed/xmage-cards.txt \
 && find . -type d -name src -not -path './src' -prune -exec rm -rf {} + \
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
COPY --from=engine /opt/fullpod/spike/mage-bench /opt/fullpod/spike/mage-bench
COPY --from=engine /opt/m2 /opt/m2
COPY --from=engine /opt/fullpod/seed /opt/fullpod/seed
# Python: the pilot harness venv (spike/mage-bench/.venv) and the server venv.
RUN cd spike/mage-bench && uv sync --frozen --no-dev -q
COPY server/pyproject.toml server/uv.lock server/README.md /opt/fullpod/server/
COPY server/src /opt/fullpod/server/src
RUN cd server && uv sync --frozen --no-dev --extra postgres -q
COPY --from=web /w/dist /opt/fullpod/web/dist
# Card index from Scryfall's oracle bulk file (built once here, read-only at runtime).
RUN url="$(curl -fsS https://api.scryfall.com/bulk-data | python3 -c 'import json,sys; print(next(d["download_uri"] for d in json.load(sys.stdin)["data"] if d["type"]=="oracle_cards"))')" \
 && curl -fsSL "$url" -o /tmp/oracle.json \
 && python3 -c 'import json; cards=json.load(open("/tmp/oracle.json")); open("/tmp/oracle.jsonl","w").writelines(json.dumps(c)+"\n" for c in cards); print(len(cards), "cards")' \
 && FULLPOD_HOME=/tmp/seedhome FULLPOD_ORACLE_JSONL=/tmp/oracle.jsonl FULLPOD_CARD_DB=/opt/fullpod/seed/cards.sqlite3 \
    server/.venv/bin/python -c 'from fullpod_server.card_data import CardIndex; CardIndex().build(); print("index built")' \
 && rm -rf /tmp/oracle.json /tmp/oracle.jsonl /tmp/seedhome
ENV FULLPOD_HOME=/data \
    FULLPOD_CARD_DB=/opt/fullpod/seed/cards.sqlite3 \
    FULLPOD_XMAGE_CARDS=/opt/fullpod/seed/xmage-cards.txt \
    FULLPOD_LLM=off
EXPOSE 8484
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s CMD curl -fsS http://127.0.0.1:8484/healthz || exit 1
CMD ["/opt/fullpod/server/.venv/bin/uvicorn", "fullpod_server.app:app", "--host", "0.0.0.0", "--port", "8484"]
