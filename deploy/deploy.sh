#!/usr/bin/env bash
# Deploy a git ref to compete.moosecodes.net.
#
#   deploy/deploy.sh                             # deploy HEAD
#   deploy/deploy.sh v0.1.0                      # deploy a tag
#   deploy/deploy.sh v0.1.0 --env ~/compete.env  # also install/replace the secrets file
#   deploy/deploy.sh HEAD --build                # build the images on the droplet
#
# Uploads `git archive` of the ref to the deploy user's home, then runs
# deploy/remote-deploy.sh with sudo. You'll be asked for the deploy user's
# sudo password once. The images are pulled from ghcr.io, where GitHub Actions
# puts them for every tag it deploys; a ref it hasn't built (HEAD, a branch)
# needs --build, which builds them on the droplet (heavy: the site shares its memory).
# $UPLOADS is expanded by the remote shell on purpose (~ is the deploy user's home there).
# shellcheck disable=SC2088,SC2029
set -euo pipefail

REF="${1:-HEAD}"
shift || true
ENV_FILE=""
MODE=pull
while [ $# -gt 0 ]; do
  case "$1" in
    --env) ENV_FILE="${2:?--env needs a path}"; shift 2
           [ -f "$ENV_FILE" ] || { echo "No such file: $ENV_FILE"; exit 1; } ;;
    --build) MODE=build; shift ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

HOST="${DEPLOY_HOST:-yesterbox}"   # SSH alias or user@host
cd "$(git rev-parse --show-toplevel)"
git rev-parse --verify --quiet "$REF^{commit}" >/dev/null || { echo "Unknown ref: $REF"; exit 1; }
VERSION="$(git describe --tags --always "$REF")"
SHA="$(git rev-parse --short "$REF^{commit}")"  # the commit, not an annotated tag object
NAME="$VERSION-$SHA"
UPLOADS='~/compete-uploads'

if [ -n "$(git status --porcelain)" ] && [ "$REF" = "HEAD" ]; then
  echo "Note: uncommitted changes are NOT deployed (git archive uses the commit)."
fi

echo "Uploading $NAME to $HOST"
ssh "$HOST" "mkdir -p $UPLOADS && chmod 700 $UPLOADS"
git archive --format=tar.gz "$REF" | ssh "$HOST" "cat > $UPLOADS/$NAME.tar.gz"
git show "$REF:deploy/remote-deploy.sh" | ssh "$HOST" "cat > $UPLOADS/remote-deploy.sh"
if [ -n "$ENV_FILE" ]; then
  ssh "$HOST" "umask 077 && cat > $UPLOADS/compete.env" < "$ENV_FILE"
fi

echo "Running the deploy on $HOST (sudo password needed)"
ssh -t "$HOST" "sudo bash $UPLOADS/remote-deploy.sh '$NAME' \$HOME/compete-uploads/$NAME.tar.gz $MODE"
