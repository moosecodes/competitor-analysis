#!/usr/bin/env bash
# Tests the CI deploy path in a throwaway Debian container with real sudo:
#   deploy/ci/remote-install-ci.sh   installs the wrapper, sudoers rule and forced-command key
#   deploy/ci/compete-ci-deploy      validates input, then runs the release's remote-deploy.sh
# It runs the forced command exactly as sshd would (as the deploy user, with
# SSH_ORIGINAL_COMMAND set) and checks it can't be talked into anything else.
#
#   deploy/tests/ci-deploy.test.sh      (needs Docker; touches nothing outside the container)
# Single-quoted $... strings below are literal on purpose (commands for bash -c, injection payloads).
# shellcheck disable=SC2016
set -euo pipefail

if [ "${INSIDE_TEST_CONTAINER:-}" != "1" ]; then
  cd "$(git rev-parse --show-toplevel)"
  exec docker run --rm -e INSIDE_TEST_CONTAINER=1 -v "$PWD:/src:ro" debian:stable-slim \
    bash /src/deploy/tests/ci-deploy.test.sh
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null && apt-get install -y -qq sudo >/dev/null 2>&1
useradd -m -s /bin/bash deploy

PASS=0
check() {
  local desc="$1"; shift
  if "$@"; then PASS=$((PASS + 1)); echo "  ok   $desc"
  else echo "  FAIL $desc"; echo "----- output -----"; echo "${OUT:-}"; exit 1; fi
}

# ------------------------------------------------------------ install
KEY_BODY="AAAAC3NzaC1lZDI1NTE5AAAAIEXAMPLEEXAMPLEEXAMPLEEXAMPLEEXAMPLEEXAMPLEE"
install_with() {  # install_with <pubkey line>
  local dir=/home/deploy/compete-ci-setup
  rm -rf "$dir"; mkdir -p "$dir"
  cp /src/deploy/ci/compete-ci-deploy /src/deploy/ci/remote-install-ci.sh "$dir/"
  printf '%s\n' "$1" > "$dir/ci_key.pub"
  set +e; OUT="$(SUDO_USER=deploy bash "$dir/remote-install-ci.sh" "$dir" 2>&1)"; STATUS=$?; set -e
}

echo "install"
install_with "ssh-rsa AAAA nope"
check "rejects a key that isn't an ed25519 CI key" [ "$STATUS" -ne 0 ]
check "nothing installed after a rejected key" [ ! -e /usr/local/sbin/compete-ci-deploy ]

echo "ssh-ed25519 AAAAOLDKEY someone-else@laptop" > /home/deploy/.ssh_existing
mkdir -p /home/deploy/.ssh && cp /home/deploy/.ssh_existing /home/deploy/.ssh/authorized_keys
install_with "ssh-ed25519 $KEY_BODY compete-github-actions"
check "installs" [ "$STATUS" -eq 0 ]
check "wrapper is root-owned 755" [ "$(stat -c '%U:%G %a' /usr/local/sbin/compete-ci-deploy)" = "root:root 755" ]
check "sudoers rule is 440 and valid" bash -c '[ "$(stat -c %a /etc/sudoers.d/compete-ci)" = 440 ] && visudo -cf /etc/sudoers.d/compete-ci >/dev/null'
check "sudoers allows only the wrapper" grep -qx 'deploy ALL=(root) NOPASSWD: /usr/local/sbin/compete-ci-deploy' /etc/sudoers.d/compete-ci
check "existing keys are kept" grep -q "someone-else@laptop" /home/deploy/.ssh/authorized_keys
check "CI key has a forced command and restrict" grep -q '^command="/usr/bin/sudo -n /usr/local/sbin/compete-ci-deploy \\"${SSH_ORIGINAL_COMMAND:-}\\"",restrict ssh-ed25519 ' /home/deploy/.ssh/authorized_keys
check "authorized_keys stays 600 and owned by deploy" [ "$(stat -c '%U %a' /home/deploy/.ssh/authorized_keys)" = "deploy 600" ]
check "setup dir removed" [ ! -e /home/deploy/compete-ci-setup ]

install_with "ssh-ed25519 ${KEY_BODY/EXAMPLE/ROTATED} compete-github-actions"
check "re-running replaces the CI key (rotation)" [ "$(grep -c compete-github-actions /home/deploy/.ssh/authorized_keys)" -eq 1 ]
check "rotated key is the one installed" grep -q ROTATED /home/deploy/.ssh/authorized_keys

# The command sshd would run for the CI key, with its escaped quotes unescaped.
FORCED="$(grep compete-github-actions /home/deploy/.ssh/authorized_keys | sed -E 's/^command="(.*)",restrict .*/\1/; s/\\"/"/g')"
LOG=/tmp/remote-deploy.calls
release() {  # release <name> <stub exit code>: archive whose remote-deploy.sh only records its call
  local dir; dir="$(mktemp -d)"; mkdir -p "$dir/deploy"
  cat > "$dir/deploy/remote-deploy.sh" <<EOF
echo "called name=\$1 tarball_exists=\$([ -f "\$2" ] && echo yes) uid=\$(id -u) sudo_user=\${SUDO_USER:-}" >> $LOG
exit $2
EOF
  tar -czf "/tmp/$1.tar.gz" -C "$dir" deploy
}
as_ci() {  # as_ci <SSH_ORIGINAL_COMMAND> [stdin file]
  set +e
  OUT="$(su deploy -s /bin/bash -c "SSH_ORIGINAL_COMMAND=\$0 && export SSH_ORIGINAL_COMMAND && $FORCED" "$1" < "${2:-/dev/null}" 2>&1)"
  STATUS=$?
  set -e
}
calls() { [ -f "$LOG" ] && wc -l < "$LOG" || echo 0; }

echo "forced command"
release v1.2.3-abc1234 0
as_ci "v1.2.3-abc1234" /tmp/v1.2.3-abc1234.tar.gz
check "a valid release runs remote-deploy.sh as root" [ "$STATUS" -eq 0 ]
check "with the release name and archive, as sudo from deploy" grep -q "called name=v1.2.3-abc1234 tarball_exists=yes uid=0 sudo_user=deploy" "$LOG"
check "no password was needed (sudo -n)" bash -c "! grep -qi password <<<\"\$0\"" "$OUT"
check "scratch dir cleaned up" bash -c '[ -z "$(ls -A /var/tmp | grep compete-ci || true)" ]'

release v1.2.4-def5678 7
as_ci "v1.2.4-def5678" /tmp/v1.2.4-def5678.tar.gz
check "a failed deploy's exit code reaches CI" [ "$STATUS" -eq 7 ]

before="$(calls)"
for bad in "" "latest" "v1.2.3" "v1.2.3-XYZ1234" "v1.2.3-abc12" "../../etc/passwd" \
           'v1.2.3-abc1234; touch /tmp/pwned' 'v1.2.3-abc1234" ; touch /tmp/pwned ; "' '$(touch /tmp/pwned)' \
           'v1.2.3-abc1234 extra'; do
  as_ci "$bad" /tmp/v1.2.3-abc1234.tar.gz
  check "refuses '${bad:-<empty>}'" bash -c "[ $STATUS -eq 2 ] && grep -q Refusing <<<\"\$0\"" "$OUT"
done
check "no injection ran" [ ! -e /tmp/pwned ]
check "nothing was deployed by a refused request" [ "$(calls)" -eq "$before" ]

as_ci "v1.2.5-0a1b2c3"
check "refuses an empty archive" bash -c "[ $STATUS -eq 2 ] && grep -q 'No release archive' <<<\"\$0\"" "$OUT"
mkdir -p /tmp/noscript && echo hi > /tmp/noscript/README && tar -czf /tmp/noscript.tar.gz -C /tmp/noscript README
as_ci "v1.2.5-0a1b2c3" /tmp/noscript.tar.gz
check "refuses an archive without deploy/remote-deploy.sh" bash -c "[ $STATUS -eq 2 ] && grep -q 'no deploy/remote-deploy.sh' <<<\"\$0\"" "$OUT"
head -c $((51 * 1024 * 1024)) /dev/zero > /tmp/big.bin
as_ci "v1.2.5-0a1b2c3" /tmp/big.bin
check "refuses an archive over 50 MB" bash -c "[ $STATUS -eq 2 ] && grep -q 'over 50 MB' <<<\"\$0\"" "$OUT"

exec 8>/run/compete-deploy.lock && flock 8
as_ci "v1.2.3-abc1234" /tmp/v1.2.3-abc1234.tar.gz
check "a second deploy waits its turn (refused while one runs)" bash -c "[ $STATUS -eq 3 ] && grep -q 'already running' <<<\"\$0\"" "$OUT"
flock -u 8

set +e; OUT="$(su deploy -s /bin/bash -c 'sudo -n /bin/true' 2>&1)"; STATUS=$?; set -e
check "the deploy user still can't sudo anything else without a password" [ "$STATUS" -ne 0 ]
set +e; OUT="$(su deploy -s /bin/bash -c 'bash /usr/local/sbin/compete-ci-deploy v1.2.3-abc1234' </tmp/v1.2.3-abc1234.tar.gz 2>&1)"; STATUS=$?; set -e
check "the wrapper refuses to run without root" bash -c "[ $STATUS -eq 2 ] && grep -q 'Must run as root' <<<\"\$0\"" "$OUT"

echo
echo "All $PASS checks passed."
