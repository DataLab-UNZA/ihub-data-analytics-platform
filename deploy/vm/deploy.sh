#!/usr/bin/env bash
# Deploy or roll back iHub on the VM (ADR-023). Runs as the ihub user:
#
#   sudo -u ihub /opt/ihub/current/deploy/vm/deploy.sh            # newest main
#   sudo -u ihub /opt/ihub/current/deploy/vm/deploy.sh 5fbb04d    # a commit, tag or branch
#
# Each commit is built in its own folder (/opt/ihub/releases/<sha>) while the live release
# keeps serving. Only a complete build goes live: /opt/ihub/current is switched to it in one
# step, both services restart, and /healthz must answer within two minutes, otherwise the
# previous release is switched back. A release built before is reused, so a rollback takes
# seconds. The three newest releases are kept.
set -euo pipefail
# shellcheck source=deploy/vm/common.sh
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/common.sh"
cd "$IHUB_HOME" # uv and git read settings from the current folder: never an unrelated one

readonly KEEP_RELEASES=3
REF="${1:-main}"

[[ $(id -un) == ihub ]] || die "run this as the ihub user: sudo -u ihub $0 $*"
[[ $REF =~ ^[A-Za-z0-9._/-]{1,100}$ ]] || die "not a commit, tag or branch name: $REF"
take_lock 900

# --- 1. Find the commit ------------------------------------------------------------------
log "Fetching $IHUB_REPO_SLUG"
git -C "$IHUB_REPO_DIR" fetch --quiet --prune --tags origin
# A branch name means the branch on GitHub; anything else is a commit or a tag.
sha="$(git -C "$IHUB_REPO_DIR" rev-parse --verify --quiet "refs/remotes/origin/${REF#origin/}^{commit}" ||
  git -C "$IHUB_REPO_DIR" rev-parse --verify --quiet "${REF}^{commit}")" ||
  die "no commit, tag or branch called $REF on GitHub"
short="${sha:0:12}"
note "$REF is $short: $(git -C "$IHUB_REPO_DIR" log -1 --format=%s "$sha")"
release="$IHUB_RELEASES/$sha"

# --- 2. Build it beside the live release -------------------------------------------------
# A release without .ready is incomplete: it is never switched to, and it is removed if this
# script stops before the build finishes.
building=""
remove_partial_build() {
  if [[ -n $building && ! -f $release/.ready ]]; then rm -rf "$release"; fi
}
trap remove_partial_build EXIT

build_release() {
  building=1
  rm -rf "$release"
  mkdir -p "$release"
  git -C "$IHUB_REPO_DIR" archive "$sha" | tar -x -C "$release"

  log "Python packages (locked, without development tools)"
  # Bytecode is compiled now: at run time the release folder is read-only to the API.
  (cd "$release" && uv sync --frozen --no-dev --python 3.12 --compile-bytecode --quiet)

  log "Web app (locked packages, production build)"
  (
    cd "$release/web"
    npm ci --no-audit --no-fund --loglevel=error
    NEXT_TELEMETRY_DISABLED=1 npm run build
    # The standalone server serves these from beside itself (as in web/Dockerfile).
    cp -r public .next/standalone/public
    cp -r .next/static .next/standalone/.next/static
    # The build's dependencies are not needed at run time: the standalone server has its own.
    rm -rf node_modules .next/cache
  )

  printf '%s\n' "$sha" >"$release/REVISION"
  touch "$release/.ready"
}

if [[ -f $release/.ready ]]; then
  log "Release $short was built before: reusing it"
else
  log "Building release $short"
  build_release
fi
touch "$release" # newest first when pruning

# --- 3. Research data, the first time -----------------------------------------------------
if [[ ! -f $IHUB_DATA/ihub.duckdb ]]; then
  log "No research data yet: downloading the newest release"
  IHUB_PYTHON="$release/.venv/bin/python" "$release/deploy/vm/refresh-data.sh" --no-restart
fi

# --- 4. Switch, restart, check, and switch back if it is not healthy ---------------------
switch_to() {
  ln -sfn "$1" "$IHUB_CURRENT.new"
  mv -Tf "$IHUB_CURRENT.new" "$IHUB_CURRENT"
}
restart_all() {
  restart_service ihub-api.service
  restart_service ihub-web.service
}

previous=""
if [[ -L $IHUB_CURRENT ]]; then previous="$(readlink -f "$IHUB_CURRENT")"; fi
log "Switching to $short"
switch_to "$release"
restart_all
if ! wait_healthy; then
  if [[ -n $previous && $previous != "$release" && -f $previous/.ready ]]; then
    log "Release $short is not healthy: switching back to $(basename "$previous" | cut -c1-12)"
    switch_to "$previous"
    restart_all
    wait_healthy || note "the previous release is not healthy either"
  fi
  die "release $short did not become healthy. Logs: sudo journalctl -u ihub-api -u ihub-web -n 200"
fi

# --- 5. Keep the newest releases, the live one and the one before it ----------------------
mapfile -t releases < <(find "$IHUB_RELEASES" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' |
  sort -rn | cut -d' ' -f2-)
for index in "${!releases[@]}"; do
  dir="${releases[$index]}"
  if ((index >= KEEP_RELEASES)) && [[ $dir != "$release" && $dir != "$previous" ]]; then
    rm -rf "$dir"
  fi
done

log "Live: $short"
