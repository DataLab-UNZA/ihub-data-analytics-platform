# Shared paths and helpers for the iHub VM scripts (ADR-023). Sourced by deploy.sh,
# refresh-data.sh and backup.sh; not run on its own.
# The constants are used by the scripts that source this file.
# shellcheck shell=bash disable=SC2034

readonly IHUB_HOME=/opt/ihub
readonly IHUB_REPO_DIR=$IHUB_HOME/repo.git    # bare clone: fetched, never checked out
readonly IHUB_RELEASES=$IHUB_HOME/releases    # one folder per commit: releases/<sha>
readonly IHUB_CURRENT=$IHUB_HOME/current      # symlink to the live release
readonly IHUB_DATA=/var/lib/ihub              # mart, SQLite stores, private files
readonly IHUB_BACKUPS=/var/backups/ihub
readonly IHUB_LOCK_FILE=$IHUB_HOME/.deploy.lock
readonly IHUB_HEALTH_URL=http://127.0.0.1:3000/healthz
readonly IHUB_REPO_SLUG=DataLab-UNZA/ihub-data-analytics-platform

# One setting from /etc/ihub/api.env (readable by the ihub group), so that it applies however
# a script is started: by systemd, by sudo or by the deploy key.
setting() { sed -n "s/^$1=//p" /etc/ihub/api.env 2>/dev/null | tail -n 1; }

# Seconds a release has to become healthy after a restart: the environment, then api.env,
# then two minutes. A slow server may need more; the tests in tests/vm use less.
IHUB_HEALTH_TIMEOUT=${IHUB_HEALTH_TIMEOUT:-$(setting IHUB_HEALTH_TIMEOUT)}
readonly IHUB_HEALTH_TIMEOUT=${IHUB_HEALTH_TIMEOUT:-120}

log() { printf '==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

# Serialises deploys and data refreshes: waits up to $1 seconds for the other to finish.
# A script started by one that holds the lock (IHUB_LOCK_HELD=1) does not wait for itself.
take_lock() {
  [[ ${IHUB_LOCK_HELD:-} == 1 ]] && return 0
  exec 9>"$IHUB_LOCK_FILE"
  flock -w "${1:-0}" 9 || die "another deploy or data refresh is still running"
  export IHUB_LOCK_HELD=1
}

# Restarts one service. The ihub user may restart ihub-api and ihub-web and nothing else
# (/etc/sudoers.d/ihub).
restart_service() {
  sudo -n /usr/bin/systemctl restart "$1"
}

# Waits up to IHUB_HEALTH_TIMEOUT seconds for /healthz to report the web app and API as up.
wait_healthy() {
  [[ $IHUB_HEALTH_TIMEOUT =~ ^[1-9][0-9]*$ ]] || die "IHUB_HEALTH_TIMEOUT must be a number of seconds"
  local deadline=$((SECONDS + IHUB_HEALTH_TIMEOUT)) body=""
  while ((SECONDS < deadline)); do
    if body="$(curl -fsS --max-time 5 "$IHUB_HEALTH_URL" 2>/dev/null)" &&
      jq -e '.status == "ok"' >/dev/null <<<"$body"; then
      note "healthy: $body"
      if ! jq -e '.mart_available' >/dev/null <<<"$body"; then
        note "warning: the research data is not available yet"
      fi
      return 0
    fi
    sleep 2
  done
  return 1
}
