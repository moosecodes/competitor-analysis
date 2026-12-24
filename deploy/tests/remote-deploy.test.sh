#!/usr/bin/env bash
# Exercises deploy/remote-deploy.sh as root in a throwaway Debian container,
# with fake `docker`, `curl` and `sleep` commands, so every branch (edge down,
# failed health check, invalid or unreloadable site file, pruning) is tested
# without a droplet.
#
#   deploy/tests/remote-deploy.test.sh
#
# Needs Docker locally. Nothing outside the container is touched.
set -euo pipefail

if [ "${INSIDE_TEST_CONTAINER:-}" != "1" ]; then
  cd "$(git rev-parse --show-toplevel)"
  exec docker run --rm -e INSIDE_TEST_CONTAINER=1 -v "$PWD:/src:ro" -w /src debian:stable-slim \
    bash /src/deploy/tests/remote-deploy.test.sh
fi

# ------------------------------------------------------------------ fakes
useradd -m deploy
FAKE=/fake; mkdir -p "$FAKE/bin"
export PATH="$FAKE/bin:$PATH" FAKE
LOG="$FAKE/calls.log"; : > "$LOG"

cat > "$FAKE/bin/docker" <<'EOF'
#!/usr/bin/env bash
echo "docker $* [cwd=$PWD version=${COMPETE_VERSION:-}]" >> "$FAKE/calls.log"
case "$1" in
  inspect) [ -f "$FAKE/edge-down" ] && exit 1; echo true ;;
  pull)    [ -f "$FAKE/pull-fails" ] && { echo "Error: manifest unknown"; exit 1; } ;;
  compose) if [[ "$*" == *" up "* && -f "$FAKE/start-fails" && "$COMPETE_VERSION" != r2 ]]; then exit 1; fi ;;
  images)  ls /opt/compete/releases 2>/dev/null | sed 's/^/compete-api:/'; echo "compete-web:old-gone"; echo "other-app:1" ;;
  exec)
    site=/opt/caddy-sites/compete.caddy
    case "$4" in
      validate) ! grep -q INVALID "$site" 2>/dev/null || { echo "Error: bad site"; exit 1; } ;;
      reload)   ! grep -q BADRELOAD "$site" 2>/dev/null || { echo "Error: reload refused"; exit 1; } ;;
    esac ;;
esac
exit 0
EOF
cat > "$FAKE/bin/curl" <<'EOF'
#!/usr/bin/env bash
[ -f "$FAKE/unhealthy" ] && exit 7
echo '{"status":"ok"}'
EOF
printf '#!/bin/sh\nexit 0\n' > "$FAKE/bin/sleep"
chmod +x "$FAKE"/bin/*

mkdir -p /opt/caddy-sites
UPLOADS=/home/deploy/compete-uploads
mkdir -p "$UPLOADS"

# Build a release tarball from the repo, optionally with a modified site block.
release() {
  local name="$1" site_extra="${2:-}" dir
  dir="$(mktemp -d)"
  cp -R /src/deploy "$dir/deploy"
  [ -z "$site_extra" ] || echo "# $site_extra" >> "$dir/deploy/compete.caddy"
  tar -czf "$UPLOADS/$name.tar.gz" -C "$dir" .
}
deploy() {  # deploy <name> [pull|build]; captures output and exit status
  set +e
  OUT="$(SUDO_USER=deploy bash /src/deploy/remote-deploy.sh "$1" "$UPLOADS/$1.tar.gz" ${2:+"$2"} 2>&1)"
  STATUS=$?
  set -e
}

PASS=0
check() {  # check <description> <command...>
  local desc="$1"; shift
  if "$@"; then PASS=$((PASS + 1)); echo "  ok   $desc"
  else echo "  FAIL $desc"; echo "----- output -----"; echo "$OUT"; exit 1; fi
}
reloads() { grep -c "caddy reload" "$LOG" || true; }
current() { basename "$(readlink -f /opt/compete/current)"; }
site_is() { cmp -s /opt/caddy-sites/compete.caddy "$1"; }

# ------------------------------------------------------------------ tests
echo "edge Caddy not running"
touch "$FAKE/edge-down"; release r0
deploy r0
check "exits non-zero" [ "$STATUS" -ne 0 ]
check "says nothing changed" grep -q "Nothing was changed" <<<"$OUT"
check "/opt/compete not created" [ ! -e /opt/compete ]
check "no compose calls" bash -c "! grep -q 'docker compose' $LOG"
rm "$FAKE/edge-down"

echo "first deploy without a secrets file"
deploy r0
check "exits non-zero" [ "$STATUS" -ne 0 ]
check "asks for compete.env" grep -q "Missing /opt/compete/shared/compete.env" <<<"$OUT"

echo "first deploy with secrets"
echo "OPENAI_API_KEY=secret" > "$UPLOADS/compete.env"
release r1; deploy r1
check "succeeds" [ "$STATUS" -eq 0 ]
check "secrets installed root:root 600" [ "$(stat -c '%U:%G %a' /opt/compete/shared/compete.env)" = "root:root 600" ]
check "uploaded secrets removed" [ ! -e "$UPLOADS/compete.env" ]
check "redis data dir owned by 999:1000" [ "$(stat -c '%u:%g %a' /opt/compete/shared/data/redis)" = "999:1000 700" ]
check "archive dir owned by the app user" [ "$(stat -c '%u:%g %a' /opt/compete/shared/data/archive)" = "10001:10001 700" ]
check "current -> r1" [ "$(current)" = r1 ]
check "pulls both images GitHub Actions built" grep -q "docker pull --quiet ghcr.io/moosecodes/compete-web:r1" "$LOG"
check "tags them with the compose file's names" grep -q "docker tag ghcr.io/moosecodes/compete-api:r1 compete-api:r1" "$LOG"
check "builds nothing here" bash -c "! grep -q 'compose.production.yaml build' $LOG"
check "starts with the release's version, never building" grep -q "compose -f deploy/compose.production.yaml up -d --no-build --remove-orphans \[cwd=/opt/compete/releases/r1 version=r1\]" "$LOG"
check "site file installed" site_is /opt/compete/releases/r1/deploy/compete.caddy
check "Caddy validated then reloaded once" [ "$(reloads)" -eq 1 ]
check "tarball removed" [ ! -e "$UPLOADS/r1.tar.gz" ]
ORIGINAL_SITE="$(mktemp)"; cp /opt/caddy-sites/compete.caddy "$ORIGINAL_SITE"

echo "redeploy with an unchanged site file"
release r2; deploy r2
check "succeeds" [ "$STATUS" -eq 0 ]
check "skips Caddy" grep -q "Caddy already serves" <<<"$OUT"
check "no extra reload" [ "$(reloads)" -eq 1 ]
check "current -> r2" [ "$(current)" = r2 ]
check "image of a deleted release removed" grep -q "docker rmi compete-web:old-gone" "$LOG"
check "other apps' images untouched" bash -c "! grep -q 'rmi other-app' $LOG"

echo "failed redeployment of the live tag"
echo "OPENAI_API_KEY=changed" > "$UPLOADS/compete.env"
touch "$FAKE/pull-fails"; release r2; deploy r2; rm "$FAKE/pull-fails"
check "same-tag pull failed" [ "$STATUS" -ne 0 ]
check "current remains usable" [ -f /opt/compete/current/deploy/compose.production.yaml ]
check "original configuration intact" grep -qx "OPENAI_API_KEY=secret" /opt/compete/shared/compete.env

echo "partial startup failure"
echo "OPENAI_API_KEY=changed" > "$UPLOADS/compete.env"
touch "$FAKE/start-fails"; release r2; deploy r2; rm "$FAKE/start-fails"
check "startup failure reported" [ "$STATUS" -ne 0 ]
check "preserved image tags" grep -q 'compete-api:r2-retry-' "$LOG"
check "restored running containers and checked health" grep -q "Previous release healthy" <<<"$OUT"
check "still on prior configuration" grep -qx "OPENAI_API_KEY=secret" /opt/compete/shared/compete.env
check "still on original release" [ "$(current)" = r2 ]

echo "health check fails"
touch "$FAKE/unhealthy"; release r3 "changed but never installed"; deploy r3; rm "$FAKE/unhealthy"
check "exits non-zero" [ "$STATUS" -ne 0 ]
check "restores the previous release" grep -q "up -d --no-build --remove-orphans \[cwd=/opt/compete/releases/r2 version=r2\]" "$LOG"
check "current still r2" [ "$(current)" = r2 ]
check "site file untouched" site_is "$ORIGINAL_SITE"

echo "images not pulled (not built, or not public)"
touch "$FAKE/pull-fails"; release r3b; deploy r3b; rm "$FAKE/pull-fails"
check "exits non-zero" [ "$STATUS" -ne 0 ]
check "says what to do" grep -q "deploy.sh <tag> --build" <<<"$OUT"
check "nothing started" bash -c "! grep -q 'releases/r3b version' $LOG"
check "release dir removed" [ ! -e /opt/compete/releases/r3b ]
check "current still r2" [ "$(current)" = r2 ]

echo "unknown mode"
release r3c; deploy r3c fetch
check "exits non-zero" [ "$STATUS" -ne 0 ]
check "says nothing changed" grep -q "Nothing was changed" <<<"$OUT"

echo "building here (deploy.sh --build)"
release r3d; deploy r3d build
check "succeeds" [ "$STATUS" -eq 0 ]
check "builds the images here" grep -q "compose -f deploy/compose.production.yaml build \[cwd=/opt/compete/releases/r3d version=r3d\]" "$LOG"
check "pulls nothing" bash -c "! grep -q 'pull --quiet ghcr.io/moosecodes/compete-web:r3d' $LOG"
check "current -> r3d" [ "$(current)" = r3d ]

echo "new site file fails validation"
release r4 "INVALID"; deploy r4
check "exits non-zero" [ "$STATUS" -ne 0 ]
check "reports the validation failure" grep -q "failed validation" <<<"$OUT"
check "previous site file restored" site_is "$ORIGINAL_SITE"
check "Caddy not reloaded" [ "$(reloads)" -eq 1 ]
check "app release itself is live (it passed health)" [ "$(current)" = r4 ]

echo "Caddy reload fails"
release r5 "BADRELOAD"; deploy r5
check "exits non-zero" [ "$STATUS" -ne 0 ]
check "reports the reload failure" grep -q "Caddy reload failed" <<<"$OUT"
check "previous site file restored" site_is "$ORIGINAL_SITE"

echo "invalid site file with no previous one"
rm /opt/caddy-sites/compete.caddy
release r6 "INVALID"; deploy r6
check "exits non-zero" [ "$STATUS" -ne 0 ]
check "new site file removed" [ ! -e /opt/caddy-sites/compete.caddy ]

echo "changed, valid site file"
release r7 "harmless comment"; deploy r7
check "succeeds" [ "$STATUS" -eq 0 ]
check "site file updated" site_is /opt/compete/releases/r7/deploy/compete.caddy
check "no backup files left in /tmp" bash -c "[ -z \"\$(find /tmp -maxdepth 1 -name 'tmp.*' -newer $ORIGINAL_SITE -type f)\" ]"

echo "release pruning"
check "keeps 5 releases" [ "$(find /opt/compete/releases -mindepth 1 -maxdepth 1 -type d | wc -l)" -eq 5 ]
check "keeps current" [ -d "/opt/compete/releases/$(current)" ]

echo
echo "All $PASS checks passed."
