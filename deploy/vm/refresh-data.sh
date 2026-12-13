#!/usr/bin/env bash
# Replace the research data with the newest release (ADR-023). Runs as the ihub user, weekly
# from ihub-data.timer (after the Monday pipeline publishes data-YYYY-MM-DD) and on the first
# deploy:
#
#   refresh-data.sh               # download if newer, then restart the API
#   refresh-data.sh --no-restart  # download only (used by deploy.sh)
#
# The download resumes after an interruption. The new file goes live only when its SHA-256
# matches the one GitHub publishes and the app can read publications from it; the old file is
# kept as ihub.duckdb.previous and restored if the API is not healthy afterwards.
set -euo pipefail
# shellcheck source=deploy/vm/common.sh
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/common.sh"
cd "$IHUB_HOME" # uv and git read settings from the current folder: never an unrelated one

restart=1
case "${1:-}" in
  "") ;;
  --no-restart) restart="" ;;
  *) die "usage: $0 [--no-restart]" ;;
esac

[[ $(id -un) == ihub ]] || die "run this as the ihub user: sudo -u ihub $0"
take_lock 3600

readonly TARGET=$IHUB_DATA/ihub.duckdb
readonly PREVIOUS=$IHUB_DATA/ihub.duckdb.previous
readonly STAMP=$IHUB_DATA/ihub.duckdb.release
python="${IHUB_PYTHON:-$IHUB_CURRENT/.venv/bin/python}"

# --- 1. The newest data release, from the public repository (no token needed) ------------
releases="$(curl -fsSL --retry 3 "https://api.github.com/repos/$IHUB_REPO_SLUG/releases?per_page=100")"
tag="$(jq -r '[.[] | select(.tag_name | startswith("data-"))] | sort_by(.created_at) | last | .tag_name // empty' <<<"$releases")"
if [[ -z $tag ]]; then
  note "no data release found: keeping the current data"
  exit 0
fi
if [[ -f $TARGET && "$(cat "$STAMP" 2>/dev/null)" == "$tag" ]]; then
  note "already on $tag"
  exit 0
fi
digest="$(jq -r --arg tag "$tag" \
  '.[] | select(.tag_name == $tag) | .assets[] | select(.name == "ihub.duckdb") | .digest // empty' <<<"$releases")"

# --- 2. Download (resumable; a partial file of an older release is discarded) -------------
partial="$IHUB_DATA/ihub.duckdb.$tag.part"
find "$IHUB_DATA" -maxdepth 1 -name 'ihub.duckdb.*.part' ! -name "ihub.duckdb.$tag.part" -delete
log "Downloading $tag"
curl -fL --retry 5 --retry-delay 15 --continue-at - --output "$partial" \
  "https://github.com/$IHUB_REPO_SLUG/releases/download/$tag/ihub.duckdb"

# --- 3. Check it before it goes live ------------------------------------------------------
if [[ $digest == sha256:* ]]; then
  if [[ "$(sha256sum "$partial" | cut -d' ' -f1)" != "${digest#sha256:}" ]]; then
    rm -f "$partial"
    die "the download of $tag does not match its published SHA-256; it was discarded"
  fi
  note "SHA-256 matches the release"
else
  note "the release publishes no SHA-256: relying on the readability check"
fi
check='import sys; from pathlib import Path; from ihub.mart.research import is_available
sys.exit(0 if is_available(Path(sys.argv[1])) else 1)'
if ! "$python" -c "$check" "$partial"; then
  rm -f "$partial"
  die "the data in $tag cannot be read by the app; it was discarded"
fi
note "the app can read publications from it"

# --- 4. Swap it in (the old file stays as .previous) --------------------------------------
if [[ -f $TARGET ]]; then ln -f "$TARGET" "$PREVIOUS"; fi
mv -f "$partial" "$TARGET"
old_tag="$(cat "$STAMP" 2>/dev/null || true)"
printf '%s\n' "$tag" >"$STAMP"
log "Now on $tag"

[[ -n $restart ]] || exit 0
restart_service ihub-api.service
if ! wait_healthy; then
  if [[ -f $PREVIOUS ]]; then
    log "The API is not healthy on $tag: restoring ${old_tag:-the previous data}"
    mv -f "$PREVIOUS" "$TARGET"
    printf '%s\n' "$old_tag" >"$STAMP"
    restart_service ihub-api.service
    wait_healthy || note "the API is not healthy on the previous data either"
  fi
  die "the API did not become healthy on $tag. Logs: sudo journalctl -u ihub-api -n 200"
fi
