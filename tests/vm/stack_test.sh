#!/usr/bin/env bash
# End-to-end test of the container deploy (ADR-024), on this machine's Docker. CI runs it;
# locally: bash tests/vm/stack_test.sh (it builds the images twice, about 10 minutes).
#
# It sends the working tree to deploy/vm/ihub-deploy exactly as GitHub does (a .tar.gz on
# standard input), with the server's folders replaced by a temporary folder, and checks:
#   1. the stack starts healthy behind Nginx, serves the sign-in page and the mart, and the
#      deploy reports the private files the api can read;
#   2. no source code is left behind, and only the deployed commit's images remain;
#   3. the app's data is in PostgreSQL, the DBeaver login can read it and change nothing;
#   4. the research mart loads into PostgreSQL from inside the api image;
#   5. the backup job writes a dump pg_restore can read;
#   6. a release that does not become healthy is undone and the previous one keeps running;
#   7. "ihub-deploy refresh-data" (what GitHub's Pipeline asks for) installs the newest data
#      release from GitHub, and any other word is refused;
#   8. the private files (student extracts, staff roster) are exactly as they were before.
set -euo pipefail

repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
work=$(mktemp -d "${TMPDIR:-/tmp}/ihub-stack-test.XXXXXX")
export IHUB_PROJECT=ihub-stack-test
export IHUB_STACK_DIR=$work/stack IHUB_CONF_DIR=$work/conf IHUB_DATA_DIR=$work/data
export IHUB_BACKUP_DIR=$work/backups IHUB_HTTP_PORT=${IHUB_TEST_HTTP_PORT:-18080}
IHUB_USER=$(id -un)
export IHUB_PG_PORT=${IHUB_TEST_PG_PORT:-15432} IHUB_USER
# Where ihub-deploy unpacks the source: only the deploy writes here, so it must end empty.
readonly SRC_TMP=$work/src
readonly BASE=http://127.0.0.1:$IHUB_HTTP_PORT

pass() { printf 'ok   %s\n' "$*"; }
fail() {
  printf 'FAIL %s\n' "$*" >&2
  exit 1
}
compose() { docker compose --project-name "$IHUB_PROJECT" --project-directory "$IHUB_STACK_DIR" -f "$IHUB_STACK_DIR/compose.yaml" "$@"; }
cleanup() {
  [[ ! -f $IHUB_STACK_DIR/compose.yaml ]] || compose --profile jobs down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E "^ihub-(api|web):(${sha_a:-x}|${sha_b:-x})$" |
    xargs -r docker image rm >/dev/null 2>&1 || true
  # Files the containers wrote belong to their users; a throwaway container removes them.
  docker run --rm -v "$work:/w" alpine:3.22 rm -rf /w/data /w/backups >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

# The working tree, as git would archive it (tracked and new files, without ignored ones).
bundle() {
  (cd "$repo" && git ls-files -z --cached --others --exclude-standard |
    tar --null --ignore-failed-read -T - --transform 's,^,src/,' -czf - 2>/dev/null)
}
deploy() { bundle | TMPDIR=$SRC_TMP "$repo/deploy/vm/ihub-deploy" "$1"; }
running_tag() { compose ps --format '{{.Image}}' api | sed 's/^ihub-api://'; }

mkdir -p "$IHUB_CONF_DIR" "$IHUB_DATA_DIR/data" "$IHUB_DATA_DIR/private/students" "$IHUB_BACKUP_DIR" "$SRC_TMP"
chmod 777 "$IHUB_DATA_DIR/data" "$IHUB_DATA_DIR/private" "$IHUB_BACKUP_DIR"
# Stand-ins for the private files (never real ones): deploys, data loads, backups and rollbacks
# must leave them exactly as they are.
printf 'synthetic student extract\n' >"$IHUB_DATA_DIR/private/students/stack-test.xlsx"
printf 'name,email\n' >"$IHUB_DATA_DIR/private/staff_roster.csv"
chmod 644 "$IHUB_DATA_DIR/private/students/stack-test.xlsx" "$IHUB_DATA_DIR/private/staff_roster.csv"
private_files() { (cd "$IHUB_DATA_DIR/private" && find . -type f -print0 | sort -z | xargs -0 sha256sum); }
private_before=$(private_files)
pg_password=$(openssl rand -hex 16)
reader_password=$(openssl rand -hex 16)
cat >"$IHUB_CONF_DIR/postgres.env" <<ENV
POSTGRES_USER=ihub
POSTGRES_DB=ihub
POSTGRES_PASSWORD=$pg_password
IHUB_READER_PASSWORD=$reader_password
ENV
cat >"$IHUB_CONF_DIR/api.env" <<ENV
IHUB_ENV=production
IHUB_REQUIRE_SIGN_IN=true
IHUB_AUTH_SECRET=$(openssl rand -hex 48)
IHUB_DATABASE_URL=postgresql://ihub:$pg_password@postgres:5432/ihub
IHUB_PUBLIC_URL=$BASE
IHUB_ALLOWED_EMAIL_DOMAIN=*
IHUB_GITHUB_TOKEN=${IHUB_GITHUB_TOKEN:-}
ENV
cat >"$IHUB_CONF_DIR/web.env" <<'ENV'
IHUB_REQUIRE_SIGN_IN=true
IHUB_REPORTING_ENABLED=false
ENV
(cd "$repo" && uv run --quiet python -c \
  "import sys; from pathlib import Path; from tests.conftest import build_mart_db; build_mart_db(Path(sys.argv[1]))" \
  "$IHUB_DATA_DIR/data/ihub.duckdb")
# On the server the data file belongs to the containers' user (10001). Here it belongs to the
# test's user, so it must be writable by all: the data refresh keeps the old file as
# ihub.duckdb.previous with a hard link, which Linux allows only on a file the caller owns or
# can both read and write (fs.protected_hardlinks).
chmod 666 "$IHUB_DATA_DIR/data/ihub.duckdb"

sha_a=$(printf 'a%.0s' {1..40})
sha_b=$(printf 'b%.0s' {1..40})

# --- 1. First deploy -------------------------------------------------------------------------
deploy "$sha_a" | tee "$work/first.log"
curl -fsS "$BASE/nginx-health" >/dev/null || fail "Nginx does not answer"
health=$(curl -fsS "$BASE/healthz")
[[ $(jq -r .status <<<"$health") == ok && $(jq -r .mart_available <<<"$health") == true ]] ||
  fail "the web app's /healthz is not ok with the mart: $health"
[[ $(curl -s -o /dev/null -w '%{http_code}' "$BASE/login") == 200 ]] || fail "the sign-in page does not load"
pass "the stack is healthy behind Nginx and the mart is readable"
[[ $(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/health") != 200 ]] ||
  fail "the API is reachable from outside the stack"
pass "only the web app is public"
for expected in "student extracts: 1 of 1 readable" "staff roster: readable"; do
  grep -q "$expected" "$work/first.log" || fail "the deploy did not report: $expected"
done
! grep -q "stack-test.xlsx" "$work/first.log" || fail "the deploy printed a private file's name"
pass "the deploy reports the private files the api can read, by count only"

# --- 2. No source code left, only this release's images ----------------------------------------
[[ -z $(ls -A "$SRC_TMP") ]] || fail "source code was left in $SRC_TMP: $(ls "$SRC_TMP")"
[[ ! -e $IHUB_STACK_DIR/src && ! -e $IHUB_STACK_DIR/Dockerfile.api ]] || fail "source code is in the stack folder"
mapfile -t tags < <(docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E '^ihub-(api|web):' | sort)
[[ ${tags[*]} == "ihub-api:$sha_a ihub-web:$sha_a" ]] || fail "unexpected iHub images: ${tags[*]}"
[[ -z $(docker buildx du --builder ihub 2>/dev/null | awk 'NR > 1 && $1 !~ /^(Shared|Private|Reclaimable|Total):/') ]] ||
  fail "iHub's build cache (which holds source code) was not emptied"
pass "no source code or build cache remains; only ihub-*:${sha_a:0:12} images"

# --- 3. App data in PostgreSQL; the DBeaver login reads and cannot write ----------------------
reader() { compose exec -T -e PGPASSWORD="$reader_password" postgres psql -h 127.0.0.1 -U ihub_reader -d ihub -tAc "$1"; }
# The API creates the auth schema when it starts; workspace and reporting appear on first use.
[[ $(reader "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'auth'") -ge 5 ]] ||
  fail "the app's account tables are not in PostgreSQL"
reader "SELECT count(*) FROM auth.users" >/dev/null || fail "the reader cannot read the app's tables"
if reader "CREATE TABLE public.x (i int)" >/dev/null 2>&1; then fail "the reader could create a table"; fi
pass "the app's data is in PostgreSQL; ihub_reader can read it and change nothing"
[[ $(docker port "$(compose ps -q postgres)" 5432/tcp) == "127.0.0.1:$IHUB_PG_PORT" ]] ||
  fail "PostgreSQL is published beyond localhost"
pass "PostgreSQL listens on the server's localhost only"

# --- 4. The mart loads into PostgreSQL from the api image ---------------------------------------
compose --profile jobs run --rm --no-TTY --entrypoint python warehouse -c \
  "import os; from pathlib import Path; from ihub.warehouse.load import load_mart; \
print(load_mart(Path('/app/data/ihub.duckdb'), os.environ['IHUB_DATABASE_URL'], 'stack-test').total_rows)" >/dev/null
[[ $(reader "SELECT count(*) FROM marts.fact_publication") -gt 0 ]] || fail "the mart did not load"
[[ $(reader "SELECT obj_description('marts'::regnamespace)") == stack-test ]] || fail "the release is not recorded"
pass "the research mart loads into PostgreSQL and the reader can query it"

# --- 5. Backup ------------------------------------------------------------------------------
compose --profile jobs run --rm --no-TTY backup >/dev/null
dump=$(find "$IHUB_BACKUP_DIR" -name 'ihub-*.dump' | head -n 1)
[[ -n $dump ]] || fail "no backup was written"
docker run --rm -v "$IHUB_BACKUP_DIR:/b:ro" postgres:17-alpine pg_restore --list "/b/$(basename "$dump")" |
  grep -q 'TABLE DATA marts fact_publication' || fail "the backup does not hold the mart"
pass "the backup is a dump pg_restore can read"

# --- 6. A release that is not healthy in time is undone ----------------------------------------
if IHUB_HEALTH_TIMEOUT=1 deploy "$sha_b" >"$work/failed.log" 2>&1; then
  fail "a release that was not healthy in time was kept"
fi
grep -q "Switching back to ${sha_a:0:12}" "$work/failed.log" || fail "the deploy did not switch back: $(tail "$work/failed.log")"
compose up --detach --wait --wait-timeout 300 >/dev/null
[[ $(running_tag) == "$sha_a" ]] || fail "the previous release is not the one running"
[[ -z $(docker image ls -q "ihub-api:$sha_b") ]] || fail "the failed release's images were kept"
[[ -z $(ls -A "$SRC_TMP") ]] || fail "the failed deploy left source code behind"
curl -fsS "$BASE/healthz" >/dev/null || fail "the previous release is not serving"
pass "an unhealthy release is undone, its images removed, and the previous one serves"

# --- 7. GitHub's data refresh -----------------------------------------------------------------
if "$repo/deploy/vm/ihub-deploy" "rm -rf /" </dev/null >/dev/null 2>&1; then
  fail "ihub-deploy accepted a command other than a commit or refresh-data"
fi
"$repo/deploy/vm/ihub-deploy" refresh-data </dev/null
[[ $(cat "$IHUB_DATA_DIR/data/ihub.duckdb.release") == data-* ]] || fail "refresh-data did not install a data release"
[[ $(reader "SELECT obj_description('marts'::regnamespace)") == data-* ]] || fail "refresh-data did not load the release into PostgreSQL"
pass "refresh-data installs the newest data release and loads it; other commands are refused"

# --- 8. Private files untouched -------------------------------------------------------------
[[ $(private_files) == "$private_before" ]] ||
  fail "the private files changed during deploys, the data load, the backup or the rollback"
pass "the private files are exactly as they were before"

printf '\nAll container deploy checks passed.\n'
