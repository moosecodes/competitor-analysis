#!/usr/bin/env bash
# One-time setup so GitHub Actions can deploy without your sudo password.
#
#   deploy/ci/install-ci-access.sh
#
# 1. Creates a fresh SSH key for CI (in a temp dir; it never stays on this Mac).
# 2. Installs, on the droplet (one sudo password prompt):
#      /usr/local/sbin/compete-ci-deploy   the only thing the key can run
#      /etc/sudoers.d/compete-ci           NOPASSWD for exactly that wrapper
#      ~deploy/.ssh/authorized_keys        the key, with a forced command and `restrict`
# 3. Stores DEPLOY_SSH_KEY, DEPLOY_HOST, DEPLOY_USER and DEPLOY_KNOWN_HOSTS as GitHub
#    Actions secrets (needs the gh CLI, logged in).
#
# Re-run it to rotate the key: the old CI key is replaced on the server and in GitHub.
# shellcheck disable=SC2029,SC2088  # remote paths (and ~) are meant to expand on the server
set -euo pipefail

HOST_ALIAS="${DEPLOY_HOST:-yesterbox}"   # SSH alias or user@host you already use for deploys
cd "$(git rev-parse --show-toplevel)"
REPO="$(gh repo view --json nameWithOwner -q .nameWithOwner)"

# Resolve the alias to what a CI runner needs: a real host name and user.
HOSTNAME_="$(ssh -G "$HOST_ALIAS" | awk '/^hostname /{print $2}')"
USER_="$(ssh -G "$HOST_ALIAS" | awk '/^user /{print $2}')"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
ssh-keygen -q -t ed25519 -N "" -C compete-github-actions -f "$TMP/ci_key"

# Pin the server's host key, checked against the connection you already trust.
ssh-keyscan -T 10 -t ed25519 "$HOSTNAME_" 2>/dev/null > "$TMP/known_hosts"
SCANNED="$(ssh-keygen -lf "$TMP/known_hosts" | awk '{print $2}')"
TRUSTED="$(ssh "$HOST_ALIAS" 'ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub' | awk '{print $2}')"
if [ -z "$SCANNED" ] || [ "$SCANNED" != "$TRUSTED" ]; then
  echo "Host key mismatch for $HOSTNAME_ (scanned $SCANNED, server says $TRUSTED). Stopping."
  exit 1
fi

echo "Uploading the CI wrapper and public key to $HOST_ALIAS ($USER_@$HOSTNAME_)"
REMOTE_DIR='~/compete-ci-setup'
ssh "$HOST_ALIAS" "rm -rf $REMOTE_DIR && mkdir -m 700 $REMOTE_DIR"
scp -q deploy/ci/compete-ci-deploy deploy/ci/remote-install-ci.sh "$TMP/ci_key.pub" "$HOST_ALIAS:compete-ci-setup/"

echo "Installing on the server (sudo password needed)"
ssh -t "$HOST_ALIAS" "sudo bash $REMOTE_DIR/remote-install-ci.sh \$HOME/compete-ci-setup"

echo "Storing GitHub Actions secrets in $REPO"
gh secret set DEPLOY_SSH_KEY --repo "$REPO" < "$TMP/ci_key"
gh secret set DEPLOY_KNOWN_HOSTS --repo "$REPO" < "$TMP/known_hosts"
gh secret set DEPLOY_HOST --repo "$REPO" --body "$HOSTNAME_"
gh secret set DEPLOY_USER --repo "$REPO" --body "$USER_"

echo "Checking the key works and is locked down"
REPLY="$(ssh -i "$TMP/ci_key" -o IdentitiesOnly=yes -o UserKnownHostsFile="$TMP/known_hosts" \
  -o StrictHostKeyChecking=yes "$USER_@$HOSTNAME_" "not-a-release" </dev/null 2>&1 || true)"
if grep -q "Refusing" <<<"$REPLY"; then
  echo "OK: the CI key reaches the wrapper and can't run anything else."
else
  echo "WARNING: the CI key didn't reach the wrapper as expected; check the steps above."
  exit 1
fi
echo "Done. Push a tag (git tag vX.Y.Z && git push origin vX.Y.Z) to deploy from GitHub Actions."
