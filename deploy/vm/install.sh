#!/usr/bin/env bash
# One-time setup of an Ubuntu 22.04 or 24.04 server for iHub in containers (ADR-024). Safe to
# run again; it also moves a server from the native setup of ADR-023 to containers.
#
#   curl -fsSLO https://raw.githubusercontent.com/DataLab-UNZA/ihub-data-analytics-platform/main/deploy/vm/install.sh
#   sudo bash install.sh --public-url http://<server IP> --admins you@unza.zm --deploy-key "ssh-ed25519 AAAA... github-deploy"
#
# Options:
#   --ref <commit|tag|branch>   what to deploy first (default: main)
#   --public-url <url>          IHUB_PUBLIC_URL, written to /etc/ihub/api.env if empty there
#   --admins <emails>           IHUB_BOOTSTRAP_ADMINS, likewise (comma-separated)
#   --deploy-key "<ssh public key>"
#                               lets GitHub (Deploy to VM, and the Pipeline's data refresh)
#                               sign in as ihub; the key can run /usr/local/sbin/ihub-deploy
#                               and nothing else
#
# It installs Docker Engine from Docker's own repository and cosign (pinned, to check image
# signatures, ADR-034); creates the ihub user (allowed to
# run Docker) and its folders; writes /etc/ihub/*.env without overwriting them, generating
# the database passwords and the sign-in secret on this server (the one change it makes: an
# API still using the database owner's login is moved to its own login, ADR-032); installs the deploy command,
# the status command (sudo ihub-status), a map of the server in /opt/ihub/README.md and
# the data-refresh and backup timers and ihub-cert (HTTPS); hardens the server with
# ihub-harden (firewall, fail2ban, kernel and SSH settings, security updates); then
# deploys --ref. No source
# code is kept: each deploy unpacks a commit into a temporary folder, builds the images and
# deletes the folder. Secrets such as the SMTP password are typed into /etc/ihub/api.env
# afterwards, by a person, on the server.
set -euo pipefail

readonly REPO_SLUG=DataLab-UNZA/ihub-data-analytics-platform
readonly SWAP_FILE=/swapfile
readonly SWAP_SIZE_GB=4 # added when the server has under 4 GB of memory and no swap
readonly HOME_DIR=/opt/ihub
readonly STACK_DIR=$HOME_DIR/stack
readonly DATA_DIR=/var/lib/ihub
readonly BACKUP_DIR=/var/backups/ihub
readonly CONF_DIR=/etc/ihub
readonly APP_UID=10001 # the api image's user (Dockerfile.api)
readonly DEPLOY_CMD=/usr/local/sbin/ihub-deploy
readonly COSIGN_VERSION=v3.1.7
readonly COSIGN_SHA256_AMD64=51c91de4d1a42872db0067b48518175e8cb08f6c1d53c21bdc8cb1c552f53afe
readonly COSIGN_SHA256_ARM64=c84ae4e7cf6e53144927a255cc74f160d737d916332d2e78eec681ec33b90977
readonly STATUS_CMD=/usr/local/bin/ihub-status
readonly HARDEN_CMD=/usr/local/sbin/ihub-harden
readonly CERT_CMD=/usr/local/sbin/ihub-cert

log() { printf '==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}
usage() {
  sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'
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

# Sets KEY=value in an env file: added when missing, filled in when empty, otherwise kept.
# The value goes through printf (a shell builtin), so a secret never appears in a process's
# arguments.
ensure_setting() {
  local file=$1 key=$2 value=$3 tmp line
  if ! grep -q "^$key=" "$file"; then
    printf '%s=%s\n' "$key" "$value" >>"$file"
  elif grep -q "^$key=$" "$file"; then
    tmp="$(mktemp)"
    while IFS= read -r line || [[ -n $line ]]; do
      if [[ $line == "$key=" ]]; then printf '%s=%s\n' "$key" "$value"; else printf '%s\n' "$line"; fi
    done <"$file" >"$tmp"
    cat "$tmp" >"$file"
    rm -f "$tmp"
  else
    return 0
  fi
  note "set $key in $file"
}
# Sets KEY=value in an env file whatever it held before (same care with secrets as above).
replace_setting() {
  local file=$1 key=$2 value=$3 tmp line
  grep -q "^$key=" "$file" || printf '%s=\n' "$key" >>"$file"
  tmp="$(mktemp)"
  while IFS= read -r line || [[ -n $line ]]; do
    if [[ $line == "$key="* ]]; then printf '%s=%s\n' "$key" "$value"; else printf '%s\n' "$line"; fi
  done <"$file" >"$tmp"
  cat "$tmp" >"$file"
  rm -f "$tmp"
}
setting() { sed -n "s/^$2=//p" "$1" | tail -n 1; }
secret() { openssl rand -hex "$1"; }

# --- 1. System packages and Docker ------------------------------------------------------------
log "System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q --no-install-recommends ca-certificates curl gnupg jq openssl

log "Docker Engine and Compose (Docker's signed apt repository)"
if ! docker compose version >/dev/null 2>&1; then
  # Ubuntu's own packages conflict with Docker's (Docker's install guide removes them first).
  for package in docker.io docker-doc docker-compose docker-compose-v2 podman-docker containerd runc; do
    apt-get remove -y -q "$package" >/dev/null 2>&1 || true
  done
  install -d -m 755 /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
    >/etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --quiet --now docker
note "$(docker --version)"
note "$(docker compose version)"

# cosign checks the signature of every image before a deploy runs it (ADR-034). The release is
# pinned by version and checksum (from the release's cosign_checksums.txt), so a changed
# download is refused; a new version is a change to these lines.
log "cosign $COSIGN_VERSION (image signatures)"
cosign_arch=$(dpkg --print-architecture)
case $cosign_arch in
  amd64) cosign_sha256=$COSIGN_SHA256_AMD64 ;;
  arm64) cosign_sha256=$COSIGN_SHA256_ARM64 ;;
  *) die "no cosign checksum for $cosign_arch" ;;
esac
if [[ "$(cosign version 2>/dev/null | sed -n 's/^GitVersion: *//p')" != "$COSIGN_VERSION" ]]; then
  cosign_tmp=$(mktemp)
  curl -fsSL --retry 3 -o "$cosign_tmp" \
    "https://github.com/sigstore/cosign/releases/download/$COSIGN_VERSION/cosign-linux-$cosign_arch"
  if ! printf '%s  %s\n' "$cosign_sha256" "$cosign_tmp" | sha256sum --check --status; then
    rm -f "$cosign_tmp"
    die "the cosign download does not match its checksum"
  fi
  install -m 755 "$cosign_tmp" /usr/local/bin/cosign
  rm -f "$cosign_tmp"
fi
note "$(cosign version 2>/dev/null | sed -n 's/^GitVersion: *//p')"

# The web image build needs about 2 GB of memory; swap keeps a small server from running out.
memory_kb="$(awk '/^MemTotal:/{print $2}' /proc/meminfo)"
if ((memory_kb < 4000000)) && [[ -z "$(swapon --noheadings)" ]]; then
  log "Adding ${SWAP_SIZE_GB} GB of swap (the server has $((memory_kb / 1024)) MB of memory)"
  fallocate -l "${SWAP_SIZE_GB}G" "$SWAP_FILE"
  chmod 600 "$SWAP_FILE"
  mkswap "$SWAP_FILE" >/dev/null
  swapon "$SWAP_FILE"
  grep -q "^$SWAP_FILE " /etc/fstab || echo "$SWAP_FILE none swap sw 0 0" >>/etc/fstab
fi

# --- 2. The ihub user and its folders ---------------------------------------------------------
log "The ihub user and its folders"
if ! id ihub >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$HOME_DIR" --create-home --shell /bin/bash ihub
fi
# Members of the docker group control Docker, which is as strong as root: ihub is used only
# by the deploy key's forced command and the timers below, and has no password.
usermod -aG docker ihub
install -d -o ihub -g ihub -m 755 "$HOME_DIR" "$STACK_DIR"
install -d -o root -g root -m 755 "$DATA_DIR"
# The containers run as uid $APP_UID: the data refresh writes data/, the API reads both.
install -d -o "$APP_UID" -g "$APP_UID" -m 750 "$DATA_DIR/data"
install -d -o "$APP_UID" -g "$APP_UID" -m 700 "$DATA_DIR/private" "$DATA_DIR/private/students" "$DATA_DIR/private/learning"
install -d -o root -g root -m 700 "$BACKUP_DIR"
# HTTPS (ADR-029): the certificate, and the challenge files Let's Encrypt fetches.
install -d -o root -g root -m 755 "$DATA_DIR/letsencrypt" "$DATA_DIR/acme"
install -d -o root -g ihub -m 750 "$CONF_DIR"

# --- 3. Move a native install (ADR-023) to containers ------------------------------------------
native_units=(ihub-api.service ihub-web.service ihub-data.timer ihub-data.service ihub-backup.timer ihub-backup.service)
if [[ -f /etc/systemd/system/ihub-api.service || -d $HOME_DIR/releases || -d $HOME_DIR/repo.git ]]; then
  log "Moving the native install to containers"
  systemctl disable --now "${native_units[@]}" >/dev/null 2>&1 || true
  for unit in "${native_units[@]}"; do rm -f "/etc/systemd/system/$unit"; done
  systemctl daemon-reload
  rm -f /etc/sudoers.d/ihub
  if systemctl list-unit-files nginx.service >/dev/null 2>&1; then
    systemctl disable --now nginx >/dev/null 2>&1 || true
    rm -f /etc/nginx/sites-enabled/ihub.conf /etc/nginx/sites-available/ihub.conf
    note "stopped the server's own Nginx: the nginx container serves port 80 now"
  fi
  # The source code, the builds and the Python and Node tools they needed.
  rm -rf "$HOME_DIR/releases" "$HOME_DIR/repo.git" "$HOME_DIR/current" "$HOME_DIR/.cache" "$HOME_DIR/.local"
  rm -f /usr/local/bin/uv /usr/local/bin/uvx
  note "removed the source code, builds and uv from the server"
  if [[ -f $DATA_DIR/ihub.duckdb && ! -f $DATA_DIR/data/ihub.duckdb ]]; then
    mv "$DATA_DIR/ihub.duckdb" "$DATA_DIR/data/ihub.duckdb"
    [[ ! -f $DATA_DIR/ihub.duckdb.release ]] || mv "$DATA_DIR/ihub.duckdb.release" "$DATA_DIR/data/"
    note "moved the research data file to $DATA_DIR/data"
  fi
  rm -f "$DATA_DIR"/ihub.duckdb*
  # The accounts, dashboards and reports of the native install stay readable by root only.
  # The containers keep them in PostgreSQL; people sign in again and get a fresh account.
  shopt -s nullglob
  old_stores=("$DATA_DIR"/*.sqlite "$DATA_DIR"/*.sqlite-*)
  shopt -u nullglob
  if ((${#old_stores[@]})); then
    install -d -o root -g root -m 700 "$DATA_DIR/native"
    mv "${old_stores[@]}" "$DATA_DIR/native/"
    note "kept the native install's SQLite stores in $DATA_DIR/native (root only)"
  fi
fi
chown -R "$APP_UID:$APP_UID" "$DATA_DIR/data" "$DATA_DIR/private"

# --- 4. Settings --------------------------------------------------------------------------------
log "Settings in $CONF_DIR (existing values are kept)"
for name in api web postgres owner; do
  if [[ ! -f $CONF_DIR/$name.env ]]; then
    : >"$CONF_DIR/$name.env"
    note "created $CONF_DIR/$name.env"
  fi
  chown root:ihub "$CONF_DIR/$name.env"
  chmod 640 "$CONF_DIR/$name.env"
done

pg=$CONF_DIR/postgres.env
ensure_setting "$pg" POSTGRES_USER ihub
ensure_setting "$pg" POSTGRES_DB ihub
ensure_setting "$pg" POSTGRES_PASSWORD "$(secret 24)"
ensure_setting "$pg" IHUB_READER_PASSWORD "$(secret 24)"

# The API's own login (ADR-032) may read and change the app's rows but not create, alter or
# drop tables. The owner's URL is kept in owner.env, read only by the jobs that need it
# (migrate, which creates the login, and warehouse); api.env points at the app login. A server
# whose API still used the owner's URL is moved over; any other URL set by hand is kept.
owner=$CONF_DIR/owner.env
db_name=$(setting "$pg" POSTGRES_DB)
owner_url="postgresql://$(setting "$pg" POSTGRES_USER):$(setting "$pg" POSTGRES_PASSWORD)@postgres:5432/$db_name"
ensure_setting "$owner" IHUB_DATABASE_URL "$owner_url"
ensure_setting "$owner" IHUB_APP_DB_ROLE ihub_app
ensure_setting "$owner" IHUB_APP_DB_PASSWORD "$(secret 24)"
app_url="postgresql://$(setting "$owner" IHUB_APP_DB_ROLE):$(setting "$owner" IHUB_APP_DB_PASSWORD)@postgres:5432/$db_name"

api=$CONF_DIR/api.env
ensure_setting "$api" IHUB_ENV production
ensure_setting "$api" IHUB_REQUIRE_SIGN_IN true
ensure_setting "$api" IHUB_AUTH_SECRET "$(secret 48)"
api_url=$(setting "$api" IHUB_DATABASE_URL)
if [[ -z $api_url || $api_url == "$owner_url" ]]; then
  replace_setting "$api" IHUB_DATABASE_URL "$app_url"
  note "the API connects as $(setting "$owner" IHUB_APP_DB_ROLE), not the database owner (ADR-032)"
fi
ensure_setting "$api" IHUB_ALLOWED_EMAIL_DOMAIN '*'
ensure_setting "$api" IHUB_REPORTING_ENABLED false
ensure_setting "$api" IHUB_BACKUP_DAYS 14
for key in IHUB_MAIL_TRANSPORT IHUB_SMTP_HOST IHUB_SMTP_USERNAME IHUB_SMTP_PASSWORD IHUB_SMTP_FROM \
  IHUB_GOOGLE_CLIENT_ID IHUB_GOOGLE_CLIENT_SECRET IHUB_PUBLIC_URL IHUB_BOOTSTRAP_ADMINS; do
  grep -q "^$key=" "$api" || printf '%s=\n' "$key" >>"$api"
done
ensure_setting "$api" IHUB_SMTP_PORT 465
ensure_setting "$api" IHUB_SMTP_SSL true
[[ -z $public_url ]] || ensure_setting "$api" IHUB_PUBLIC_URL "${public_url%/}"
[[ -z $admins ]] || ensure_setting "$api" IHUB_BOOTSTRAP_ADMINS "$admins"

web=$CONF_DIR/web.env
ensure_setting "$web" IHUB_REQUIRE_SIGN_IN "$(setting "$api" IHUB_REQUIRE_SIGN_IN)"
ensure_setting "$web" IHUB_REPORTING_ENABLED "$(setting "$api" IHUB_REPORTING_ENABLED)"
ensure_setting "$web" IHUB_SHOW_PREVIEWS false

# --- 5. Deploy and status commands, server map, timers, firewall --------------------------------
log "The deploy, status and hardening commands and the server map"
resolved="$(curl -fsSL --retry 3 -H 'Accept: application/vnd.github.sha' \
  "https://api.github.com/repos/$REPO_SLUG/commits/$ref")" || die "no commit, tag or branch called $ref on GitHub"
[[ $resolved =~ ^[0-9a-f]{40}$ ]] || die "GitHub did not return a commit for $ref"
sha=$resolved
note "$ref is ${sha:0:12}"
fetch() { # fetch <file in deploy/vm> <destination> <mode>: from the same commit as the deploy
  local tmp
  tmp="$(mktemp)"
  curl -fsSL --retry 3 -o "$tmp" "https://raw.githubusercontent.com/$REPO_SLUG/$sha/deploy/vm/$1" ||
    die "could not download deploy/vm/$1"
  if [[ $3 == 755 ]]; then
    [[ $(head -n 1 "$tmp") == '#!/usr/bin/env bash' ]] || die "the downloaded $1 is not a script"
  fi
  install -o root -g root -m "$3" "$tmp" "$2"
  rm -f "$tmp"
}
fetch ihub-deploy "$DEPLOY_CMD" 755
fetch ihub-status "$STATUS_CMD" 755
fetch ihub-harden "$HARDEN_CMD" 755
fetch ihub-cert "$CERT_CMD" 755
fetch SERVER_README.md "$HOME_DIR/README.md" 644
# A line in the login message, so whoever signs in knows where to look.
cat >/etc/update-motd.d/90-ihub <<'MOTD'
#!/bin/sh
printf '\niHub server: "sudo ihub-status" shows what is running; the map is /opt/ihub/README.md\n'
MOTD
chmod 755 /etc/update-motd.d/90-ihub

if [[ -n $deploy_key ]]; then
  log "GitHub deploy key (can only run $DEPLOY_CMD)"
  install -d -o ihub -g ihub -m 700 "$HOME_DIR/.ssh"
  keys="$HOME_DIR/.ssh/authorized_keys"
  key_body="$(cut -d' ' -f1,2 <<<"$deploy_key")"
  touch "$keys"
  # One line per key; an earlier line for the same key (ADR-023's command) is replaced.
  grep -vF "$key_body" "$keys" >"$keys.new" || true
  printf 'command="%s",restrict %s\n' "$DEPLOY_CMD" "$deploy_key" >>"$keys.new"
  mv "$keys.new" "$keys"
  chown ihub:ihub "$keys"
  chmod 600 "$keys"
  # "*" (no password can match) rather than useradd's "!" (locked), which sshd may refuse
  # even for key sign-in.
  usermod -p '*' ihub
  if grep -Eq '^(allowusers|allowgroups) ' < <(sshd -T 2>/dev/null); then
    note "warning: sshd limits who may sign in (AllowUsers/AllowGroups): add ihub there"
  fi
fi

log "Timers: data refresh (daily 05:00 UTC) and database backup (daily 01:30 UTC)"
job_unit() { # job_unit <name> <description> <command>
  cat >"/etc/systemd/system/ihub-$1.service" <<UNIT
[Unit]
Description=$2
Requires=docker.service
After=docker.service

[Service]
Type=oneshot
User=ihub
Group=ihub
WorkingDirectory=$STACK_DIR
ExecStart=$3
UNIT
}
# The data refresh is the same command GitHub's Pipeline runs: it waits for a deploy.
job_unit data "iHub research data refresh (newest release, loaded into PostgreSQL)" \
  "$DEPLOY_CMD refresh-data"
job_unit backup "iHub PostgreSQL backup" \
  "/usr/bin/docker compose --project-name ihub --project-directory $STACK_DIR -f $STACK_DIR/compose.yaml --profile jobs run --rm --no-TTY backup"
cat >/etc/systemd/system/ihub-data.timer <<'UNIT'
# Daily at 05:00 UTC (07:00 in Lusaka): a backup for the Pipeline, which asks for a refresh
# as soon as it has published the week's release. With nothing new it changes nothing.
# Runs late after a shutdown.
[Unit]
Description=Daily iHub research data refresh (backup for the Pipeline's own request)

[Timer]
OnCalendar=*-*-* 05:00:00 UTC
Persistent=true
RandomizedDelaySec=10min

[Install]
WantedBy=timers.target
UNIT
cat >/etc/systemd/system/ihub-backup.timer <<'UNIT'
# Daily at 01:30 UTC (03:30 in Lusaka). Runs late after a shutdown.
[Unit]
Description=Daily iHub database backup

[Timer]
OnCalendar=*-*-* 01:30:00 UTC
Persistent=true
RandomizedDelaySec=5min

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --quiet ihub-data.timer ihub-backup.timer
systemctl start ihub-data.timer ihub-backup.timer

# Firewall, fail2ban, kernel and SSH settings, security updates (deploy/vm/ihub-harden).
"$HARDEN_CMD"

# --- 6. First deploy ----------------------------------------------------------------------------
log "Deploying ${sha:0:12} (GitHub's source, unpacked, built and deleted)"
curl -fsSL --retry 3 "https://codeload.github.com/$REPO_SLUG/tar.gz/$sha" |
  sudo -u ihub -H env -C "$HOME_DIR" "$DEPLOY_CMD" "$sha"

log "Loading the newest research data (it may take a few minutes)"
systemctl start ihub-data.service || note "the data refresh failed: see journalctl -u ihub-data"

cat <<DONE

iHub is running in containers. Still to do, by a person on this server:
  1. sudo nano $CONF_DIR/api.env   (SMTP settings for sign-in codes; Google sign-in once HTTPS is on)
  HTTPS: sudo $CERT_CMD issue <name, e.g. 1-2-3-4.sslip.io> <your email>
  2. cd $STACK_DIR && sudo -u ihub docker compose up -d --force-recreate api web
  3. Once you sign in to this server with an SSH key: sudo $HARDEN_CMD --ssh-keys-only
See docs/DEPLOYMENT.md for DBeaver, HTTPS, deploys from GitHub and backups.
DONE
