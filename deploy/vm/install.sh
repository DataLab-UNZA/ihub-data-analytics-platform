#!/usr/bin/env bash
# One-time setup of an Ubuntu 22.04 or 24.04 server for iHub (ADR-023). Safe to run again.
#
#   curl -fsSLO https://raw.githubusercontent.com/DataLab-UNZA/ihub-data-analytics-platform/main/deploy/vm/install.sh
#   sudo bash install.sh --public-url http://<server IP> --admins you@unza.zm
#
# Options:
#   --ref <commit|tag|branch>   what to deploy first (default: main)
#   --public-url <url>          IHUB_PUBLIC_URL, written to /etc/ihub/api.env if empty there
#   --admins <emails>           IHUB_BOOTSTRAP_ADMINS, likewise (comma-separated)
#   --deploy-key "<ssh public key>"
#                               lets GitHub's Deploy to VM workflow sign in as ihub; the key
#                               can run a deploy and nothing else
#
# It installs the system packages, Node.js, uv and Python; creates the ihub user, its folders,
# the systemd services and timers, the Nginx site and the firewall rules; writes
# /etc/ihub/*.env without overwriting them (generating the sign-in secret on this server);
# then runs the first deploy. Secrets such as the SMTP password are typed into
# /etc/ihub/api.env afterwards, by a person, on the server.
set -euo pipefail

readonly REPO_URL=https://github.com/DataLab-UNZA/ihub-data-analytics-platform.git
readonly NODE_MAJOR=24     # active LTS
readonly UV_VERSION=0.13.7
readonly PYTHON_VERSION=3.12
readonly SWAP_FILE=/swapfile
readonly SWAP_SIZE_GB=4    # added when the server has under 4 GB of memory and no swap
# The same paths as deploy/vm/common.sh (this script runs before the code is on the server).
readonly HOME_DIR=/opt/ihub
readonly REPO_DIR=$HOME_DIR/repo.git
readonly DATA_DIR=/var/lib/ihub
readonly BACKUP_DIR=/var/backups/ihub
readonly CONF_DIR=/etc/ihub

log() { printf '==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}
usage() {
  sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

ref=main
public_url=""
admins=""
deploy_key=""
while (($#)); do
  case "$1" in
    --ref) ref="${2:?}"; shift 2 ;;
    --public-url) public_url="${2:?}"; shift 2 ;;
    --admins) admins="${2:?}"; shift 2 ;;
    --deploy-key) deploy_key="${2:?}"; shift 2 ;;
    -h | --help) usage 0 ;;
    *) printf 'unknown option: %s\n\n' "$1" >&2; usage 1 ;;
  esac
done

[[ $(id -u) == 0 ]] || die "run this with sudo"
cd /
# shellcheck source=/dev/null
. /etc/os-release
[[ ${ID:-} == ubuntu ]] || die "this script supports Ubuntu only (found ${PRETTY_NAME:-unknown})"
[[ $ref =~ ^[A-Za-z0-9._/-]{1,100}$ ]] || die "not a commit, tag or branch name: $ref"
[[ -z $public_url || $public_url =~ ^https?://[A-Za-z0-9.:-]+/?$ ]] || die "--public-url must look like http://1.2.3.4 or https://example.org"
[[ -z $admins || $admins =~ ^[A-Za-z0-9._%+@,-]+$ ]] || die "--admins must be email addresses separated by commas"
[[ -z $deploy_key || $deploy_key =~ ^(ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa)\ [A-Za-z0-9+/=]+(\ [A-Za-z0-9@._-]+)?$ ]] ||
  die "--deploy-key must be one SSH public key line (type, key and an optional one-word comment)"

# Commands run as ihub start in its home, not in the folder install.sh was started from:
# uv and git read settings from the current folder, and ihub may not read an admin's home.
as_ihub() { (cd "$HOME_DIR" && sudo -u ihub -H "$@"); }

# Sets KEY=value in an env file when the key is there with an empty value. The value goes
# through printf (a shell builtin), so a secret never appears in a process's arguments.
set_if_empty() {
  local file=$1 key=$2 value=$3 tmp line
  grep -q "^$key=$" "$file" || return 0
  tmp="$(mktemp)"
  while IFS= read -r line || [[ -n $line ]]; do
    if [[ $line == "$key=" ]]; then printf '%s=%s\n' "$key" "$value"; else printf '%s\n' "$line"; fi
  done <"$file" >"$tmp"
  cat "$tmp" >"$file"
  rm -f "$tmp"
  note "set $key in $file"
}

# --- 1. System packages ---------------------------------------------------------------------
log "System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q --no-install-recommends \
  git curl ca-certificates gnupg jq nginx sqlite3 ufw unattended-upgrades build-essential openssl

# Security updates install themselves (the Ubuntu default, made explicit).
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT

log "Node.js $NODE_MAJOR (NodeSource, signed repository)"
if ! command -v node >/dev/null || (($(node -p 'process.versions.node.split(".")[0]') < NODE_MAJOR)); then
  install -d -m 755 /etc/apt/keyrings
  curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key |
    gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg
  echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_$NODE_MAJOR.x nodistro main" \
    >/etc/apt/sources.list.d/nodesource.list
  apt-get update -q
  apt-get install -y -q nodejs
fi
note "node $(node --version)"

log "uv $UV_VERSION"
if [[ "$(/usr/local/bin/uv --version 2>/dev/null | cut -d' ' -f2)" != "$UV_VERSION" ]]; then
  # An unmanaged install: the pinned binary only, no shell profile changes or self-updates.
  curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" | env UV_UNMANAGED_INSTALL=/usr/local/bin sh
fi
note "$(/usr/local/bin/uv --version)"

# The web build needs about 2 GB of memory; swap keeps a small server from running out.
memory_kb="$(awk '/^MemTotal:/{print $2}' /proc/meminfo)"
if ((memory_kb < 4000000)) && [[ -z "$(swapon --noheadings)" ]]; then
  log "Adding ${SWAP_SIZE_GB} GB of swap (the server has $((memory_kb / 1024)) MB of memory)"
  fallocate -l "${SWAP_SIZE_GB}G" "$SWAP_FILE"
  chmod 600 "$SWAP_FILE"
  mkswap "$SWAP_FILE" >/dev/null
  swapon "$SWAP_FILE"
  grep -q "^$SWAP_FILE " /etc/fstab || echo "$SWAP_FILE none swap sw 0 0" >>/etc/fstab
fi

# --- 2. Service user, folders and code ------------------------------------------------------
log "The ihub user and its folders"
if ! id ihub >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$HOME_DIR" --create-home --shell /bin/bash ihub
fi
install -d -o ihub -g ihub -m 755 "$HOME_DIR" "$HOME_DIR/releases"
install -d -o ihub -g ihub -m 750 "$DATA_DIR"
install -d -o ihub -g ihub -m 700 "$DATA_DIR/private" "$DATA_DIR/private/students" "$BACKUP_DIR"
install -d -o root -g ihub -m 750 "$CONF_DIR"

log "Code (a bare clone that deploys fetch from)"
if [[ ! -d $REPO_DIR ]]; then
  as_ihub git init --quiet --bare "$REPO_DIR"
  as_ihub git -C "$REPO_DIR" remote add origin "$REPO_URL"
  as_ihub git -C "$REPO_DIR" config remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*'
fi
as_ihub git -C "$REPO_DIR" fetch --quiet --prune --tags origin
sha="$(as_ihub git -C "$REPO_DIR" rev-parse --verify --quiet "refs/remotes/origin/${ref#origin/}^{commit}" ||
  as_ihub git -C "$REPO_DIR" rev-parse --verify --quiet "${ref}^{commit}")" ||
  die "no commit, tag or branch called $ref on GitHub"
note "$ref is ${sha:0:12}"
from_repo() { as_ihub git -C "$REPO_DIR" show "$sha:deploy/vm/$1"; }

log "Python $PYTHON_VERSION (managed by uv)"
as_ihub /usr/local/bin/uv python install --quiet "$PYTHON_VERSION"

# --- 3. Settings ------------------------------------------------------------------------------
log "Settings in $CONF_DIR (existing files are kept)"
for name in api web; do
  if [[ ! -f $CONF_DIR/$name.env ]]; then
    from_repo "$name.env.example" >"$CONF_DIR/$name.env"
    note "created $CONF_DIR/$name.env"
  fi
  chown root:ihub "$CONF_DIR/$name.env"
  chmod 640 "$CONF_DIR/$name.env"
done
set_if_empty "$CONF_DIR/api.env" IHUB_AUTH_SECRET "$(openssl rand -hex 48)"
[[ -z $public_url ]] || set_if_empty "$CONF_DIR/api.env" IHUB_PUBLIC_URL "${public_url%/}"
[[ -z $admins ]] || set_if_empty "$CONF_DIR/api.env" IHUB_BOOTSTRAP_ADMINS "$admins"

# --- 4. Services, permissions, web server, firewall --------------------------------------------
log "systemd services and timers"
for unit in ihub-api.service ihub-web.service ihub-data.service ihub-data.timer \
  ihub-backup.service ihub-backup.timer; do
  from_repo "systemd/$unit" >"/etc/systemd/system/$unit"
  chmod 644 "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --quiet ihub-api.service ihub-web.service
systemctl enable --quiet --now ihub-data.timer ihub-backup.timer

# The ihub user may restart its two services and nothing else.
sudoers="$(mktemp)"
cat >"$sudoers" <<'SUDO'
ihub ALL=(root) NOPASSWD: /usr/bin/systemctl restart ihub-api.service, /usr/bin/systemctl restart ihub-web.service
SUDO
visudo -cqf "$sudoers" || die "the sudoers rule did not validate"
install -m 440 "$sudoers" /etc/sudoers.d/ihub
rm -f "$sudoers"

if [[ -n $deploy_key ]]; then
  log "GitHub deploy key (can only run a deploy)"
  install -d -o ihub -g ihub -m 700 "$HOME_DIR/.ssh"
  keys="$HOME_DIR/.ssh/authorized_keys"
  touch "$keys"
  key_body="$(cut -d' ' -f1,2 <<<"$deploy_key")"
  if ! grep -qF "$key_body" "$keys"; then
    printf 'command="%s/current/deploy/vm/ssh-deploy.sh",restrict %s\n' "$HOME_DIR" "$deploy_key" >>"$keys"
  fi
  chown ihub:ihub "$keys"
  chmod 600 "$keys"
  # "*" (no password can match) rather than useradd's "!" (locked), which sshd may refuse
  # even for key sign-in.
  usermod -p '*' ihub
  if sshd -T 2>/dev/null | grep -Eq '^(allowusers|allowgroups) '; then
    note "warning: sshd limits who may sign in (AllowUsers/AllowGroups): add ihub there"
  fi
fi

log "Nginx"
from_repo nginx/ihub.conf >/etc/nginx/sites-available/ihub.conf
ln -sfn /etc/nginx/sites-available/ihub.conf /etc/nginx/sites-enabled/ihub.conf
rm -f /etc/nginx/sites-enabled/default
nginx -t -q
systemctl enable --quiet --now nginx
systemctl reload nginx

log "Firewall"
mapfile -t ssh_ports < <({
  sshd -T 2>/dev/null | awk '/^port /{print $2}'
  # Ubuntu 24.04 can start sshd from ssh.socket, whose ports replace those in sshd_config.
  if systemctl is-active --quiet ssh.socket; then
    systemctl show --property=Listen --value ssh.socket | grep -oE '[0-9]+ \(Stream\)' | cut -d' ' -f1
  fi
} | sort -un)
((${#ssh_ports[@]})) || die "could not read the SSH port from sshd; the firewall was not changed"
for port in "${ssh_ports[@]}"; do ufw limit "$port/tcp" >/dev/null; done
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null
note "open: SSH (${ssh_ports[*]}, rate-limited), 80, 443"

# --- 5. First deploy -------------------------------------------------------------------------
log "First deploy"
# The scripts of the commit being deployed run it; later deploys use the live release's copy.
bootstrap="$(as_ihub mktemp -d)"
trap 'rm -rf "$bootstrap"' EXIT
as_ihub git -C "$REPO_DIR" archive "$sha" deploy/vm | as_ihub tar -x -C "$bootstrap"
as_ihub "$bootstrap/deploy/vm/deploy.sh" "$sha"

cat <<DONE

iHub is installed and running. Still to do, by a person on this server:
  1. sudo nano $CONF_DIR/api.env   (SMTP settings for sign-in codes; Google sign-in once HTTPS is on)
  2. sudo systemctl restart ihub-api.service ihub-web.service
See docs/DEPLOYMENT_VM.md in the repository for HTTPS, deploys from GitHub and backups.
DONE
