#!/usr/bin/env bash
# Builds and starts one commit of iHub as containers (ADR-024). It is not kept on the server:
# ihub-deploy unpacks the commit into a temporary folder and runs this copy from it, and
# deletes the folder afterwards, so no source code stays on the server.
#
#   deploy.sh <40-character commit> <unpacked source folder>
#
# 1. build the images ihub-api:<commit> and ihub-web:<commit> from the source;
# 2. install the stack's configuration (compose.yaml, Nginx, PostgreSQL init) beside the
#    running one, then switch to it, prepare the database (the migrate job: schemas and the
#    API's own login, ADR-032) and start the new containers;
# 3. wait until every container reports healthy; if one does not, go back to the previous
#    configuration and images and fail;
#    then say which private files (student extracts, staff roster) the api can read;
# 4. delete every other iHub image and iHub's build cache, which holds source code.
#
# Images are built by iHub's own BuildKit builder ("ihub"), so emptying its cache never
# touches another project's.
set -euo pipefail

readonly SHA=${1:-}
readonly SRC=${2:-}
readonly STACK_DIR=${IHUB_STACK_DIR:-/opt/ihub/stack}
readonly CONF_DIR=${IHUB_CONF_DIR:-/etc/ihub}
readonly DATA_DIR=${IHUB_DATA_DIR:-/var/lib/ihub}
readonly BACKUP_DIR=${IHUB_BACKUP_DIR:-/var/backups/ihub}
readonly LOG_DIR=${IHUB_LOG_DIR:-/var/log/ihub}
readonly HTTP_PORT=${IHUB_HTTP_PORT:-80}
readonly HTTPS_PORT=${IHUB_HTTPS_PORT:-443}
readonly PG_PORT=${IHUB_PG_PORT:-5432}
readonly WAIT_SECONDS=${IHUB_HEALTH_TIMEOUT:-300}
readonly PROJECT=${IHUB_PROJECT:-ihub}
readonly BUILDER=ihub
readonly SOURCE_URL=https://github.com/DataLab-UNZA/ihub-data-analytics-platform

log() { printf '==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

[[ $SHA =~ ^[0-9a-f]{40}$ ]] || die "usage: deploy.sh <40-character commit> <source folder>"
[[ -d $SRC && -f $SRC/Dockerfile.api && -f $SRC/web/Dockerfile ]] || die "no iHub source in $SRC"
[[ $WAIT_SECONDS =~ ^[1-9][0-9]*$ ]] || die "IHUB_HEALTH_TIMEOUT must be a number of seconds"
for name in api web postgres; do
  [[ -r $CONF_DIR/$name.env ]] || die "missing $CONF_DIR/$name.env (run install.sh first)"
done
short=${SHA:0:12}

# Deploys never overlap: the second waits up to 30 minutes for the first.
mkdir -p "$STACK_DIR"
exec 9>"$STACK_DIR/.deploy.lock"
flock -w 1800 9 || die "another deploy is still running"

compose() { docker compose --project-name "$PROJECT" --project-directory "$STACK_DIR" -f "$STACK_DIR/compose.yaml" "$@"; }
tag_of() { sed -n 's/^IHUB_TAG=//p' "$1/.env" 2>/dev/null || true; }

# --- 1. Images ------------------------------------------------------------------------------
log "Building images for $short"
mkdir -p "$SRC/data" # Dockerfile.api copies it; the data itself is mounted, never built in
docker buildx inspect "$BUILDER" >/dev/null 2>&1 ||
  docker buildx create --name "$BUILDER" --driver docker-container >/dev/null
build() { # build <image> <context> [docker build options...]
  local image=$1 context=$2
  shift 2
  docker buildx build --builder "$BUILDER" --load --pull --quiet \
    --label "org.opencontainers.image.revision=$SHA" \
    --label "org.opencontainers.image.source=$SOURCE_URL" \
    -t "$image:$SHA" "$@" "$context" >/dev/null
  note "$image:$short"
}
forget_build() { docker buildx prune --builder "$BUILDER" --all --force >/dev/null 2>&1 || true; }
trap forget_build EXIT # the cache holds source code, even when a build fails
build ihub-api "$SRC" -f "$SRC/Dockerfile.api"
build ihub-web "$SRC/web"

# --- 2. Configuration -----------------------------------------------------------------------
previous_tag=$(tag_of "$STACK_DIR")
staged="$STACK_DIR.new"
rm -rf "$staged"
mkdir -p "$staged"
cp "$SRC/deploy/vm/compose.yaml" "$staged/compose.yaml"
cp -R "$SRC/deploy/vm/nginx" "$SRC/deploy/vm/postgres" "$staged/"
chmod 755 "$staged"/postgres/initdb/*.sh
cat >"$staged/.env" <<ENV
IHUB_TAG=$SHA
IHUB_CONF_DIR=$CONF_DIR
IHUB_DATA_DIR=$DATA_DIR
IHUB_BACKUP_DIR=$BACKUP_DIR
IHUB_LOG_DIR=$LOG_DIR
IHUB_HTTP_PORT=$HTTP_PORT
IHUB_HTTPS_PORT=$HTTPS_PORT
IHUB_PG_PORT=$PG_PORT
ENV
docker compose --project-name "$PROJECT" --project-directory "$staged" -f "$staged/compose.yaml" config --quiet ||
  die "the new compose.yaml is not valid; nothing was changed"

# The live configuration is kept as stack.previous until the new one is healthy.
switch_config() { # switch_config <from> <to-previous>
  rm -rf "$STACK_DIR.previous"
  if [[ -f $STACK_DIR/compose.yaml ]]; then
    mkdir -p "$STACK_DIR.previous"
    cp -a "$STACK_DIR/." "$STACK_DIR.previous/"
  fi
  find "$STACK_DIR" -mindepth 1 -maxdepth 1 ! -name .deploy.lock -exec rm -rf {} +
  cp -a "$1/." "$STACK_DIR/"
  rm -rf "$1"
}

log "Starting $short (was ${previous_tag:0:12})"
switch_config "$staged"
# The schemas and the API's login are ready before the API starts; the job only adds what is
# missing and resets the login's privileges, so it is safe to run on every deploy.
migrate() { compose --profile jobs run --rm --no-TTY migrate 2>&1 | sed 's/^/    migrate: /'; }
if ! { migrate && compose up --detach --remove-orphans --wait --wait-timeout "$WAIT_SECONDS"; }; then
  log "The new containers are not healthy"
  compose ps --all || true
  for service in api web nginx; do
    printf -- '--- last log lines of %s\n' "$service"
    compose logs --no-color --tail 30 "$service" 2>&1 || true
  done
  if [[ -d $STACK_DIR.previous && -n $previous_tag ]]; then
    log "Switching back to ${previous_tag:0:12}"
    find "$STACK_DIR" -mindepth 1 -maxdepth 1 ! -name .deploy.lock -exec rm -rf {} +
    cp -a "$STACK_DIR.previous/." "$STACK_DIR/"
    compose up --detach --remove-orphans --wait --wait-timeout "$WAIT_SECONDS" ||
      note "the previous release is not healthy either"
  fi
  docker image rm "ihub-api:$SHA" "ihub-web:$SHA" >/dev/null 2>&1 || true
  die "release $short did not become healthy; the previous release is running"
fi
rm -rf "$STACK_DIR.previous"
note "every container is healthy"

# The private files are copied by hand and never touched by a deploy (docs/DEPLOYMENT.md).
# A file the api cannot read looks like a missing one, so say what it can read: counts only,
# never a name, because this output is the GitHub run's log. "warning:" lines also become
# warnings on the run's summary page. A warning never fails the deploy.
log "Private files"
compose exec -T api python -m ihub.private_files 2>/dev/null |
  while IFS= read -r line; do
    note "$line"
    [[ $line != warning:* ]] || printf '::warning title=Private files on the server::%s\n' "${line#warning: }"
  done || note "warning: the private files could not be checked"

# --- 3. Clean up ------------------------------------------------------------------------------
log "Removing old images and the build cache"
docker image ls --format '{{.Repository}}:{{.Tag}}' |
  awk -v keep="$SHA" -F: '($1 == "ihub-api" || $1 == "ihub-web") && $2 != keep' |
  xargs -r docker image rm >/dev/null
docker image prune --force --filter "label=org.opencontainers.image.source=$SOURCE_URL" >/dev/null
forget_build
log "Live: $short"
