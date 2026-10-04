#!/usr/bin/env bash
# Build the image on Fly's remote builder and deploy it, then wait for the box
# to come back healthy. `./deploy.sh dev` (fly.dev.toml → fullpod-dev) or
# `./deploy.sh prod` (fly.toml → fullpod). Steps, in order:
#   1. preflight: flyctl logged in, engine pin present, warn on a dirty tree
#   2. fly deploy -c <config> --remote-only --ha=false
#      (the Dockerfile reads engine/mage.pin from the build context)
#   3. fly status, then poll https://<app>.fly.dev/healthz until 200
#      (cold wake ≈ 5 s, engine ready ≈ 30 s; grace is 180 s)
# Flags: -y skips the dirty-tree prompt, --logs tails `fly logs` afterwards.
#   --cold builds the image from zero (--no-cache) and stops there
#   (--build-only): nothing is deployed, no machine is touched. Every real
#   deploy reuses the builder's layer cache, so only a cold build proves the
#   image still builds at all — the monthly one runs here
#   (.github/workflows/cold-build.yml, docs/deploy-fly.md §11).
#   Card data is not a flag: the image does `FROM ghcr.io/narfman0/fullpod-oracle:latest`
#   and picks up whatever the oracle workflow last published (docs/derived-data.md).
set -euo pipefail
cd "$(dirname "$0")"

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

target=""; yes=0; logs=0; cold=0
for a in "$@"; do
  case "$a" in
    dev|prod) target=$a ;;
    -y|--yes) yes=1 ;;
    --logs) logs=1 ;;
    --cold) cold=1 ;;
    -h|--help) usage ;;
    *) echo "unknown argument: $a" >&2; usage 1 ;;
  esac
done
[ -n "$target" ] || { echo "usage: ./deploy.sh dev|prod [-y] [--logs] [--cold]" >&2; exit 1; }

case "$target" in
  dev)  cfg=fly.dev.toml ;;
  prod) cfg=fly.toml
        if [ "$yes" != 1 ] && [ "$cold" != 1 ]; then
          read -r -p "Deploying PROD (fullpod). AGENTS.md says 'no prod deploy yet'. Continue? [y/N] " r
          [[ "$r" =~ ^[Yy]$ ]] || exit 1
        fi ;;
esac
app=$(sed -n 's/^app *= *"\(.*\)"/\1/p' "$cfg")
[ -n "$app" ] || { echo "no app = \"…\" in $cfg" >&2; exit 1; }

# 1. preflight. The CLI ships as both names; CI's setup-flyctl installs only
# `flyctl`, a local install also leaves a `fly` symlink.
fly=$(command -v fly || command -v flyctl) || { echo "flyctl not installed (https://fly.io/docs/flyctl/install/)" >&2; exit 1; }
# An app-scoped deploy token (CI) authenticates every command below but is not
# a user, so `auth whoami` rejects it — that check is for interactive use only.
if [ -z "${FLY_API_TOKEN:-}" ] && ! "$fly" auth whoami >/dev/null 2>&1; then
  echo "flyctl is not logged in — run: fly auth login   (interactive, then re-run this)" >&2
  exit 1
fi
pin=$(cat engine/mage.pin)
if [ -n "$(git status --porcelain)" ]; then
  echo "working tree is dirty; the build context is what's on disk, not HEAD:"
  git status --short | head -20
  if [ "$yes" != 1 ]; then
    # --cold releases nothing, so the question is only about what gets built.
    [ "$cold" = 1 ] && q="Build anyway?" || q="Deploy anyway?"
    read -r -p "$q [y/N] " r
    [[ "$r" =~ ^[Yy]$ ]] || exit 1
  fi
fi
echo "==> $app  ($cfg)  repo $(git rev-parse --short HEAD)  engine pin ${pin:0:12}"

# 2. build + deploy. --ha=false: one machine, one volume (fly.toml [[mounts]]).
# Layer cache does the work here: with only client changes the builder reuses
# the engine, the venvs and the seeds, and rebuilds the web stage alone.
build_args=()
# Stamp the image with what it was built from, so /api/status can answer
# "what is on the box?" — a by-hand deploy of a dirty tree says so.
sha="$(git rev-parse HEAD)"; [ -n "$(git status --porcelain)" ] && sha="$sha-dirty"
build_args+=(--build-arg "GIT_SHA=$sha")
# --cold: build from zero and stop. The builder's layer cache is shared with
# every deploy (the first promotion reused 31 layers), so a green deploy says
# nothing about whether the image still builds — rot in the engine clone/patch
# stage would only surface when the cache is evicted. Nothing is released and
# no machine is touched; a failure is the whole point of the run.
if [ "$cold" = 1 ]; then
  echo "==> cold build only: --no-cache --build-only, nothing is deployed"
  exec "$fly" deploy -c "$cfg" --remote-only --build-only --no-cache "${build_args[@]}"
fi
"$fly" deploy -c "$cfg" --remote-only --ha=false "${build_args[@]}"

# 3. wait for healthy
"$fly" status -c "$cfg"
url="https://$app.fly.dev"
echo "==> waiting for $url/healthz (engine boot ≈ 30 s on Fly)…"
deadline=$((SECONDS + 300))
until code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$url/healthz") && [ "$code" = 200 ]; do
  if [ $SECONDS -ge $deadline ]; then
    echo "!! not healthy after 300 s (last: HTTP ${code:-none}). Try: fly logs -c $cfg" >&2
    exit 1
  fi
  sleep 5
done
echo "==> healthy: $url   (status: $url/api/status)"
[ "$logs" = 1 ] && exec "$fly" logs -c "$cfg"
exit 0
