#!/usr/bin/env bash
# Runs ON THE DROPLET as root (via sudo), started by deploy/deploy.sh:
#
#   sudo bash remote-deploy.sh <release-name> <path-to-release.tar.gz> [pull|build]
#
# The images are built by GitHub Actions (.github/workflows/deploy.yml) and pulled from
# ghcr.io; nothing is built here, so a build can't use up the droplet's memory and take the
# site down (it did once, v0.1.152). `build` (deploy/deploy.sh --build) builds them here instead,
# for a release GitHub Actions hasn't built.
#
# 0. Stops before changing anything if the edge Caddy (edge-caddy-1) isn't running
# 1. Creates /opt/compete and installs the secrets file on first run
# 2. Unpacks the release, pulls its images (or builds them) and starts the stack
# 3. Waits for /api/health on 127.0.0.1:8110, then points `current` at the release
#    (or restores the previous release if the health check fails)
# 4. If deploy/compete.caddy changed, installs it as /opt/caddy-sites/compete.caddy,
#    validates and reloads Caddy, and puts the previous file back if either fails
#
# Caddy is the standalone edge app in /opt/edge (container edge-caddy-1, host
# network), so the app only listens on 127.0.0.1.
set -euo pipefail

RELEASE_NAME="$1"
TARBALL="$2"
MODE="${3:-pull}"
REGISTRY="${COMPETE_REGISTRY:-ghcr.io/moosecodes}"   # where deploy.yml pushes the images
BASE=/opt/compete
OWNER="${SUDO_USER:-deploy}"
UPLOADS="$(getent passwd "$OWNER" | cut -d: -f6)/compete-uploads"
BIND=127.0.0.1               # the edge Caddy uses host networking
PORT=8110
HEALTH_URL="http://$BIND:$PORT/api/health"
EDGE=edge-caddy-1            # the Caddy container, from /opt/edge
EDGE_CONFIG=/etc/caddy/Caddyfile
SITES_DIR=/opt/caddy-sites   # imported by the edge Caddy
SITE_FILE="$SITES_DIR/compete.caddy"
DOMAIN=compete.moosecodes.net
REDIS_UID=999                # the redis user in redis:7.4-alpine
REDIS_GID=1000
APP_UID=10001                # the app user in backend/Dockerfile (api and worker)
KEEP=5

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
log() { printf '\n==> %s\n' "$*"; }

# ------------------------------------------------------------ 0. preflight
# Nothing below is safe without the edge: the app only listens on 127.0.0.1.
if [ "$(docker inspect -f '{{.State.Running}}' "$EDGE" 2>/dev/null)" != "true" ]; then
  echo "$EDGE isn't running. This app needs the /opt/edge Caddy; start it first."
  echo "Nothing was changed."
  exit 1
fi
[ -d "$SITES_DIR" ] || { echo "$SITES_DIR is missing (it should come with /opt/edge). Nothing was changed."; exit 1; }
[ -f "$TARBALL" ] || { echo "Release archive not found: $TARBALL"; exit 1; }
case "$MODE" in pull|build) ;; *) echo "Unknown mode '$MODE' (pull or build). Nothing was changed."; exit 1 ;; esac

# ---------------------------------------------------------------- 1. layout
log "Preparing $BASE"
install -d -o "$OWNER" -g "$OWNER" "$BASE" "$BASE/releases"
install -d -m 700 -o root -g root "$BASE/shared"
install -d -m 755 -o root -g root "$BASE/shared/data"
# Redis AOF files, written by the redis container's user
install -d -m 700 -o "$REDIS_UID" -g "$REDIS_GID" "$BASE/shared/data/redis"
# The permanent report archive (SQLite), written by the worker
install -d -m 700 -o "$APP_UID" -g "$APP_UID" "$BASE/shared/data/archive"
LIVE_ENV="$BASE/shared/compete.env"
ENV_FILE="$LIVE_ENV"
# Only one deploy may move current or publish a configuration at a time.
exec 9>"$BASE/shared/deploy.lock"
flock -n 9 || { echo "Another deploy is running."; exit 1; }
PREVIOUS=""
[ -L "$BASE/current" ] && PREVIOUS="$(readlink -f "$BASE/current")"
if [ -f "$UPLOADS/compete.env" ]; then
  ENV_FILE="$(mktemp "$BASE/shared/.staged.XXXXXXXX")"
  STAGED="$ENV_FILE"
  trap 'rm -f "$STAGED"' EXIT
  install -m 600 -o root -g root "$UPLOADS/compete.env" "$ENV_FILE"
  shred -u "$UPLOADS/compete.env" 2>/dev/null || rm -f "$UPLOADS/compete.env"
fi
[ -f "$ENV_FILE" ] || { echo "Missing $ENV_FILE (see deploy/compete.env.example)."; exit 1; }

# Preserve existing directories and local image tags even on a same-tag retry.
RELEASE="$BASE/releases/$RELEASE_NAME"
if [ -e "$RELEASE" ]; then
  RELEASE="$(mktemp -d "$RELEASE-retry-XXXXXXXX")"
fi
LOCAL_TAG="$(basename "$RELEASE")"
log "Unpacking $RELEASE_NAME"
install -d -o "$OWNER" -g "$OWNER" "$RELEASE"
tar -xzf "$TARBALL" -C "$RELEASE"
chown -R "$OWNER:$OWNER" "$RELEASE"
touch "$RELEASE"   # tar can restore an older mtime on the dir; pruning sorts by mtime
rm -f "$TARBALL"

compose() {
  local dir="$1"; shift
  (cd "$dir" && COMPETE_VERSION="$(basename "$dir")" COMPETE_BIND="$BIND" COMPETE_PORT="$PORT" \
    COMPETE_ENV_FILE="$ENV_FILE" COMPETE_DATA_DIR="$BASE/shared/data" \
    docker compose -f deploy/compose.production.yaml "$@")
}

if [ "$MODE" = build ]; then
  log "Building images here"
  # The web build uploads source maps to Sentry when compete.env has SENTRY_AUTH_TOKEN; it goes
  # to the build as a secret (deploy/compose.production.yaml), never into an image.
  SENTRY_AUTH_TOKEN="$(sed -n 's/^SENTRY_AUTH_TOKEN=//p' "$ENV_FILE" | tail -1)" compose "$RELEASE" build
else
  log "Pulling the images GitHub Actions built"
  # Tagged with the names the compose file uses (compete-api:<release>), so starting, pruning
  # and restoring a previous release work as they always have.
  for app in api web; do
    remote="$REGISTRY/compete-$app:$RELEASE_NAME"
    if ! docker pull --quiet "$remote"; then
      rm -rf "$RELEASE"
      echo "Couldn't pull $remote. Has GitHub Actions built this release (Actions > Deploy)?"
      echo "To build it here instead: deploy/deploy.sh <tag> --build. The live release and configuration are unchanged."
      exit 1
    fi
    docker tag "$remote" "compete-$app:$LOCAL_TAG"
    docker rmi "$remote" >/dev/null   # removes the registry's name; the image stays
  done
fi
wait_for_health() {
  for _ in $(seq 1 45); do
    if curl -fsS --connect-timeout 2 --max-time 5 "$HEALTH_URL" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  return 1
}

rollback() {
  echo "Deployment failed. Recent logs:"
  compose "$RELEASE" logs --tail 60 || true
  if [ -n "$PREVIOUS" ] && [ -d "$PREVIOUS" ]; then
    log "Restoring previous release $(basename "$PREVIOUS")"
    ENV_FILE="$LIVE_ENV"
    if compose "$PREVIOUS" up -d --no-build --remove-orphans && wait_for_health; then
      echo "Previous release healthy."
    else
      echo "Rollback failed or previous release unhealthy. Operator intervention required." >&2
    fi
  else
    echo "No previous release to restore. Check the containers before retrying." >&2
  fi
  exit 1
}

log "Starting containers"
compose "$RELEASE" up -d --no-build --remove-orphans || rollback
log "Waiting for health check on $HEALTH_URL"
wait_for_health || rollback
# The previous configuration stays in place until the candidate is healthy.
if [ "$ENV_FILE" != "$LIVE_ENV" ]; then
  mv -f "$ENV_FILE" "$LIVE_ENV" || rollback
  ENV_FILE="$LIVE_ENV"
  echo "Installed new secrets file."
fi
ln -sfn "$RELEASE" "$BASE/current"

# Keep the newest $KEEP releases (never this one or the one it replaced), and
# only the images that belong to them.
# shellcheck disable=SC2012  # release names are <tag>-<sha>, no odd characters
ls -1dt "$BASE"/releases/* | tail -n +$((KEEP + 1)) | while read -r old; do
  [ "$old" = "$RELEASE" ] || [ "$old" = "$PREVIOUS" ] || rm -rf "$old"
done
docker images --format '{{.Repository}}:{{.Tag}}' | { grep -E '^compete-(api|web):' || true; } | while read -r image; do
  [ -d "$BASE/releases/${image#*:}" ] || docker rmi "$image" >/dev/null 2>&1 || true
done
docker image prune -f >/dev/null

# ----------------------------------------------------------------- 4. Caddy
# The edge Caddy imports every /opt/caddy-sites/*.caddy file. Install this
# site's block there, never in /opt/edge or another app's config.
SITE_SRC="$RELEASE/deploy/compete.caddy"
if cmp -s "$SITE_SRC" "$SITE_FILE"; then
  log "Caddy already serves $DOMAIN"
else
  log "Installing $SITE_FILE"
  BACKUP=""
  if [ -f "$SITE_FILE" ]; then
    BACKUP="$(mktemp)"
    cp -p "$SITE_FILE" "$BACKUP"
  fi
  restore_site() {
    if [ -n "$BACKUP" ]; then mv "$BACKUP" "$SITE_FILE"; else rm -f "$SITE_FILE"; fi
  }
  install -m 644 -o root -g root "$SITE_SRC" "$SITE_FILE"

  if ! output="$(docker exec "$EDGE" caddy validate --config "$EDGE_CONFIG" --adapter caddyfile 2>&1)"; then
    echo "$output" | tail -20
    echo "New site file failed validation; restored the previous one. Caddy was not reloaded."
    restore_site
    exit 1
  fi
  if ! output="$(docker exec "$EDGE" caddy reload --config "$EDGE_CONFIG" --adapter caddyfile 2>&1)"; then
    echo "$output" | tail -20
    echo "Caddy reload failed; restored the previous site file. Caddy keeps running its old config."
    restore_site
    exit 1
  fi
  [ -z "$BACKUP" ] || rm -f "$BACKUP"
  echo "Caddy reloaded."
fi

log "Deployed $RELEASE_NAME"
