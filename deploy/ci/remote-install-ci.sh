#!/usr/bin/env bash
# Runs ON THE DROPLET as root (via sudo), started once by deploy/ci/install-ci-access.sh:
#
#   sudo bash remote-install-ci.sh <dir with compete-ci-deploy and ci_key.pub>
#
# Installs the CI deploy wrapper, a sudoers rule for exactly that wrapper, and the CI
# public key with a forced command. Safe to re-run: it replaces the previous CI key.
set -euo pipefail

SRC="$1"
OWNER="${SUDO_USER:-deploy}"
HOME_DIR="$(getent passwd "$OWNER" | cut -d: -f6)"
WRAPPER=/usr/local/sbin/compete-ci-deploy
SUDOERS=/etc/sudoers.d/compete-ci
KEY_COMMENT=compete-github-actions

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
PUBKEY="$(tr -d '\r' < "$SRC/ci_key.pub")"
[[ "$PUBKEY" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+\ $KEY_COMMENT$ ]] || { echo "Unexpected public key format."; exit 1; }

echo "==> Installing $WRAPPER"
install -m 0755 -o root -g root "$SRC/compete-ci-deploy" "$WRAPPER"

echo "==> Installing $SUDOERS"
TMP="$(mktemp)"
printf '# Lets the GitHub Actions key deploy compete (and nothing else) without a password.\n%s ALL=(root) NOPASSWD: %s\n' "$OWNER" "$WRAPPER" > "$TMP"
visudo -cf "$TMP" >/dev/null
install -m 0440 -o root -g root "$TMP" "$SUDOERS"
rm -f "$TMP"

echo "==> Authorizing the CI key for $OWNER (forced command, no shell)"
AUTH="$HOME_DIR/.ssh/authorized_keys"
install -d -m 700 -o "$OWNER" -g "$OWNER" "$HOME_DIR/.ssh"
touch "$AUTH"
# shellcheck disable=SC2016  # $SSH_ORIGINAL_COMMAND is expanded by sshd's shell at login, not here
LINE='command="/usr/bin/sudo -n '"$WRAPPER"' \"${SSH_ORIGINAL_COMMAND:-}\"",restrict '"$PUBKEY"
grep -v " $KEY_COMMENT\$" "$AUTH" > "$AUTH.new" || true
printf '%s\n' "$LINE" >> "$AUTH.new"
chown "$OWNER:$OWNER" "$AUTH.new"
chmod 600 "$AUTH.new"
mv "$AUTH.new" "$AUTH"

[[ "$SRC" == */compete-ci-setup ]] && rm -rf "$SRC"
echo "==> Done. The CI key can only run: sudo $WRAPPER <release-name>"
