#!/usr/bin/env bash
# Nightly copies of the app's own data (ADR-023): accounts (auth), saved charts and
# dashboards (workspace) and quarterly reporting. Runs as the ihub user from
# ihub-backup.timer. SQLite's online backup makes a consistent copy while the app runs; each
# copy is checked before the backup counts, and backups older than IHUB_BACKUP_DAYS
# (default 14) are removed. The research mart is not copied: it is downloaded again from the
# data releases. Copy /var/backups/ihub off the server too: a backup on the same disk does
# not survive the disk.
set -euo pipefail
# shellcheck source=deploy/vm/common.sh
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/common.sh"
cd "$IHUB_HOME" # uv and git read settings from the current folder: never an unrelated one

[[ $(id -un) == ihub ]] || die "run this as the ihub user: sudo -u ihub $0"
keep_days="${IHUB_BACKUP_DAYS:-14}"
[[ $keep_days =~ ^[1-9][0-9]*$ ]] || die "IHUB_BACKUP_DAYS must be a whole number of days (1 or more)"

umask 077
# A backup is written under a .partial name and renamed only once every copy has passed its
# check, so /var/backups/ihub holds complete backups only. Leftovers of a failed run go first.
find "$IHUB_BACKUPS" -mindepth 1 -maxdepth 1 -type d -name '*.partial' -exec rm -rf {} +
destination="$IHUB_BACKUPS/$(date -u +%Y-%m-%dT%H%M%SZ)"
partial="$destination.partial"
mkdir "$partial"

copied=0
for source_db in \
  "${IHUB_AUTH_DB_PATH:-$IHUB_DATA/auth.sqlite}" \
  "${IHUB_WORKSPACE_DB_PATH:-$IHUB_DATA/workspace.sqlite}" \
  "${IHUB_REPORTING_DB_PATH:-$IHUB_DATA/reporting.sqlite}"; do
  [[ -f $source_db ]] || continue
  copy="$partial/$(basename "$source_db")"
  sqlite3 "$source_db" ".backup '$copy'"
  [[ "$(sqlite3 "$copy" 'PRAGMA integrity_check;')" == ok ]] ||
    die "the copy of $source_db failed its integrity check; no backup was kept"
  copied=$((copied + 1))
done
mv "$partial" "$destination"
log "Backed up $copied database(s) to $destination"

find "$IHUB_BACKUPS" -mindepth 1 -maxdepth 1 -type d ! -name '*.partial' -mtime "+$keep_days" \
  -exec rm -rf {} +
