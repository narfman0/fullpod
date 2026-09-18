#!/usr/bin/env bash
# Build the image on Fly's remote builder and deploy it, then wait for the box
# to come back healthy. `./deploy.sh dev` (fly.dev.toml → fullpod-dev) or
# `./deploy.sh prod` (fly.toml → fullpod). Steps, in order:
#   1. preflight: flyctl logged in, engine pin present, warn on a dirty tree
#   2. fly deploy -c <config> --remote-only --ha=false
#      (the Dockerfile reads engine/mage.pin from the build context)
#   3. fly status, then poll https://<app>.fly.dev/healthz until 200
#      (cold wake ≈ 5 s, engine ready ≈ 30 s; grace is 180 s)
# Flags: -y skips the dirty-tree prompt, --logs tails `fly logs` afterwards,
#   --refresh-cards re-fetches everything Scryfall: the oracle bulk and the
#   flavor-name / token-art seeds (cached stages of their own, otherwise reused
#   across deploys; docs/deploy-fly.md §5c).
set -euo pipefail
cd "$(dirname "$0")"

usage() { sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

target=""; yes=0; logs=0; refresh=0
for a in "$@"; do
  case "$a" in
    dev|prod) target=$a ;;
    -y|--yes) yes=1 ;;
    --logs) logs=1 ;;
    --refresh-cards) refresh=1 ;;
    -h|--help) usage ;;
    *) echo "unknown argument: $a" >&2; usage 1 ;;
  esac
done
[ -n "$target" ] || { echo "usage: ./deploy.sh dev|prod [-y] [--logs] [--refresh-cards]" >&2; exit 1; }

case "$target" in
  dev)  cfg=fly.dev.toml ;;
  prod) cfg=fly.toml
        if [ "$yes" != 1 ]; then
          read -r -p "Deploying PROD (fullpod). TODO.md says 'no prod deploy yet'. Continue? [y/N] " r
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
    read -r -p "Deploy anyway? [y/N] " r
    [[ "$r" =~ ^[Yy]$ ]] || exit 1
  fi
fi
echo "==> $app  ($cfg)  repo $(git rev-parse --short HEAD)  engine pin ${pin:0:12}"

# 2. build + deploy. --ha=false: one machine, one volume (fly.toml [[mounts]]).
# Layer cache does the work here: with only client changes the remote builder
# reuses the engine, the oracle bulk, the venvs and the seeds, and rebuilds the
# web stage alone. --refresh-cards is the one knob that deliberately busts it.
build_args=()
[ "$refresh" = 1 ] && build_args+=(--build-arg "ORACLE_REFRESH=$(date -u +%Y%m%dT%H%M%SZ)")
# Stamp the image with what it was built from, so /api/status can answer
# "what is on the box?" — a by-hand deploy of a dirty tree says so.
sha="$(git rev-parse HEAD)"; [ -n "$(git status --porcelain)" ] && sha="$sha-dirty"
build_args+=(--build-arg "GIT_SHA=$sha")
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
