#!/usr/bin/env bash
# Test of deploy/vm/ihub-harden (ADR-028, module M1), in a throwaway Ubuntu 24.04 container
# with the real sshd and fail2ban. CI runs it; locally: bash tests/vm/harden_test.sh
#
# The container has no systemd, so the script runs with --no-apply: it writes its files and
# the real tools check them. It checks that:
#   1. sshd accepts the SSH settings, and root and empty-password sign-in are off;
#   2. a second run changes nothing;
#   3. --ssh-keys-only is refused until the person running it has a key, then turns
#      passwords off, a later plain run keeps them off and --ssh-passwords turns them on;
#   4. fail2ban accepts its settings, never bans /etc/ihub/trusted-cidrs and refuses a
#      malformed entry there;
#   5. fail2ban's filter finds the address in the line Nginx writes when it refuses a request.
set -euo pipefail

repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)

docker run --rm -i -v "$repo/deploy/vm/ihub-harden:/usr/local/sbin/ihub-harden:ro" ubuntu:24.04 bash -s <<'TEST'
set -euo pipefail
pass() { printf 'ok   %s\n' "$*"; }
fail() { printf 'FAIL %s\n' "$*" >&2; exit 1; }
sshd_value() { sshd -T -C user=zadmin,host=h,addr=192.0.2.1 | awk -v k="$1" '$1 == k {print $2}'; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends openssh-server fail2ban python3-systemd iptables >/dev/null
mkdir -p /run/sshd
useradd --create-home zadmin
export SUDO_USER=zadmin

# --- 1. SSH settings ------------------------------------------------------------------------
ihub-harden --no-apply >/tmp/first.log
sshd -t || fail "sshd refuses the settings"
[[ $(sshd_value permitrootlogin) == no ]] || fail "root may still sign in"
[[ $(sshd_value permitemptypasswords) == no ]] || fail "empty passwords are still allowed"
[[ $(sshd_value maxauthtries) == 4 ]] || fail "MaxAuthTries is not 4"
[[ $(sshd_value passwordauthentication) == yes ]] || fail "passwords were turned off without being asked"
pass "sshd accepts the settings; root and empty-password sign-in are off; passwords untouched"

# --- 2. A second run changes nothing ----------------------------------------------------------
ihub-harden --no-apply >/tmp/second.log
! grep -q 'wrote ' /tmp/second.log || fail "a second run rewrote: $(grep 'wrote ' /tmp/second.log)"
pass "a second run changes nothing"

# --- 3. Keys only, and only for someone who has a key ----------------------------------------
if ihub-harden --no-apply --ssh-keys-only >/tmp/refused.log 2>&1; then
  fail "passwords were turned off for someone who has no key"
fi
grep -q 'ssh-copy-id' /tmp/refused.log || fail "the refusal does not say how to add a key"
[[ $(sshd_value passwordauthentication) == yes ]] || fail "the refused run changed the settings"
install -d -o zadmin -m 700 /home/zadmin/.ssh
echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl test" >/home/zadmin/.ssh/authorized_keys
ihub-harden --no-apply --ssh-keys-only >/dev/null
sshd -t || fail "sshd refuses the keys-only settings"
[[ $(sshd_value passwordauthentication) == no ]] || fail "--ssh-keys-only did not turn passwords off"
ihub-harden --no-apply >/dev/null
[[ $(sshd_value passwordauthentication) == no ]] || fail "a plain run turned passwords back on"
ihub-harden --no-apply --ssh-passwords >/dev/null
[[ $(sshd_value passwordauthentication) == yes ]] || fail "--ssh-passwords did not turn passwords on"
pass "keys only is refused without a key, kept by later runs and undone by --ssh-passwords"

# --- 4. fail2ban settings -------------------------------------------------------------------
mkdir -p /etc/ihub
printf '# the campus\n10.0.0.0/8\n\n2001:db8::/32 # tests\n' >/etc/ihub/trusted-cidrs
ihub-harden --no-apply >/dev/null
fail2ban-client --test >/tmp/f2b.log 2>&1 || fail "fail2ban refuses its settings: $(tail -5 /tmp/f2b.log)"
grep -Eq '^ignoreip = 127\.0\.0\.1/8 ::1 10\.0\.0\.0/8 2001:db8::/32$' /etc/fail2ban/jail.d/ihub.local ||
  fail "trusted addresses are not exempt: $(grep ignoreip /etc/fail2ban/jail.d/ihub.local)"
[[ -f /var/log/ihub/edge/error.log ]] || fail "the Nginx log fail2ban reads was not created"
printf 'not-an-address; rm -rf /\n' >>/etc/ihub/trusted-cidrs
if ihub-harden --no-apply >/dev/null 2>&1; then fail "a malformed trusted address was accepted"; fi
pass "fail2ban accepts its settings and exempts trusted addresses; malformed ones are refused"

# --- 5. The filter matches Nginx's refusal line -------------------------------------------------
line='2026/12/17 16:41:35 [warn] 30#30: *812 limiting requests, excess: 80.960 by zone "ihub_pages", client: 203.0.113.9, server: _, request: "GET /healthz HTTP/1.1", host: "localhost"'
fail2ban-regex "$line" nginx-limit-req | grep -q '^Lines: 1 lines, 0 ignored, 1 matched' ||
  fail "fail2ban's filter does not match Nginx's refusal line"
pass "fail2ban's filter reads the client address from Nginx's refusal line"
TEST
printf '\nAll server hardening checks passed.\n'
