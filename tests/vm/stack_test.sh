#!/usr/bin/env bash
# End-to-end test of the container deploy (ADR-024), on this machine's Docker. CI runs it;
# locally: bash tests/vm/stack_test.sh (it builds the images twice, about 10 minutes).
#
# It sends the working tree to deploy/vm/ihub-deploy exactly as GitHub does (a .tar.gz on
# standard input), with the server's folders replaced by a temporary folder, and checks:
#   1. the stack starts healthy behind Nginx, serves the sign-in page and the mart, and the
#      deploy reports the private files the api can read;
#   2. no source code is left behind, and only the deployed commit's images remain;
#   3. the app's data is in PostgreSQL, the DBeaver login can read it and change nothing; the
#      deploy's migrate job made every schema and the API's own login, which can use the
#      app's rows but not create or drop tables, rewrite the audit log or read the mart (M6);
#   4. the research mart loads into PostgreSQL from inside the api image;
#   5. the backup job writes a dump pg_restore can read;
#   6. a release that does not become healthy is undone and the previous one keeps running;
#      a release is pulled only when cosign finds it signed with the trusted key, by its
#      signed digest; a missing, unsigned or wrongly signed one changes nothing (ADR-034,
#      M8: a local registry and key stand in for GitHub's registry and keyless signing);
#   7. "ihub-deploy refresh-data" (what GitHub's Pipeline asks for) installs the newest data
#      release from GitHub, and any other word is refused;
#   8. the edge holds (ADR-028, M1): every container has memory, CPU and process limits and
#      no-exec temporary folders, the API runs two workers, Nginx refuses odd methods and
#      probes for hidden files, cuts off a client that sends its headers too slowly, answers
#      bursts with 429 and logs each refusal where fail2ban reads it;
#   9. HTTPS (ADR-029, M2): ihub-cert refuses addresses and does nothing without a
#      certificate; Nginx serves Let's Encrypt's challenge folder; with a certificate (a
#      self-signed one here) Nginx switches to HTTPS with HSTS, TLS 1.2 and 1.3 only and
#      HTTP/2, port 80 redirects except for the challenge folder, and a renewal reloads it;
#      pages carry a fresh CSP nonce and each security header once, a cross-site POST gets
#      403 and design previews answer 404 (M4);
#  10. the private files (student extracts, staff roster) are exactly as they were before.
set -euo pipefail

repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
work=$(mktemp -d "${TMPDIR:-/tmp}/ihub-stack-test.XXXXXX")
export IHUB_PROJECT=ihub-stack-test
export IHUB_STACK_DIR=$work/stack IHUB_CONF_DIR=$work/conf IHUB_DATA_DIR=$work/data
export IHUB_BACKUP_DIR=$work/backups IHUB_LOG_DIR=$work/logs IHUB_HTTP_PORT=${IHUB_TEST_HTTP_PORT:-18080}
export IHUB_HTTPS_PORT=${IHUB_TEST_HTTPS_PORT:-18443}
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
  docker rm --force "$IHUB_PROJECT-registry" >/dev/null 2>&1 || true
  docker image ls --format '{{.Repository}}:{{.Tag}}' |
    grep -E "^(localhost:[0-9]+/)?ihub-(api|web):(${sha_a:-x}|${sha_b:-x}|${sha_c:-x}|${sha_d:-x}|${sha_e:-x})$" |
    xargs -r docker image rm >/dev/null 2>&1 || true
  # Files the containers wrote belong to their users; a throwaway container removes them.
  docker run --rm -v "$work:/w" alpine:3.22 rm -rf /w/data /w/backups /w/logs >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

# The working tree, as git would archive it (tracked and new files, without ignored ones).
# The source as Deploy to VM sends it; with GOOGLE_ENV set, plus that Google sign-in file.
bundle() {
  local google
  google=$(mktemp -d)
  if [[ -n ${GOOGLE_ENV:-} ]]; then
    mkdir "$google/.deploy" && printf '%s\n' "$GOOGLE_ENV" >"$google/.deploy/google.env"
  fi
  {
    (cd "$repo" && git ls-files -z --cached --others --exclude-standard)
    [[ -z ${GOOGLE_ENV:-} ]] || printf '%s\0' "$google/.deploy/google.env"
  } | tar -C "$repo" --null --ignore-failed-read --transform "s,^${google#/}/,," \
    --transform 's,^,src/,' -czf - -T - 2>/dev/null
  rm -rf "$google"
}
deploy() { bundle | TMPDIR=$SRC_TMP "$repo/deploy/vm/ihub-deploy" "$@"; }
running_tag() { compose ps --format '{{.Image}}' api | sed 's/^ihub-api://'; }

mkdir -p "$IHUB_CONF_DIR" "$IHUB_DATA_DIR/data" "$IHUB_DATA_DIR/private/students" "$IHUB_BACKUP_DIR" "$SRC_TMP" \
  "$IHUB_DATA_DIR/letsencrypt" "$IHUB_DATA_DIR/acme/.well-known/acme-challenge"
# certbot runs as root without capabilities, so it can write only where everyone may.
chmod 777 "$IHUB_DATA_DIR/data" "$IHUB_DATA_DIR/private" "$IHUB_BACKUP_DIR" "$IHUB_DATA_DIR/letsencrypt"
# Stand-ins for the private files (never real ones): deploys, data loads, backups and rollbacks
# must leave them exactly as they are.
printf 'synthetic student extract\n' >"$IHUB_DATA_DIR/private/students/stack-test.xlsx"
printf 'name,email\n' >"$IHUB_DATA_DIR/private/staff_roster.csv"
chmod 644 "$IHUB_DATA_DIR/private/students/stack-test.xlsx" "$IHUB_DATA_DIR/private/staff_roster.csv"
private_files() { (cd "$IHUB_DATA_DIR/private" && find . -type f -print0 | sort -z | xargs -0 sha256sum); }
private_before=$(private_files)
pg_password=$(openssl rand -hex 16)
reader_password=$(openssl rand -hex 16)
app_password=$(openssl rand -hex 16)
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
IHUB_DATABASE_URL=postgresql://ihub_app:$app_password@postgres:5432/ihub
IHUB_PUBLIC_URL=$BASE
IHUB_ALLOWED_EMAIL_DOMAIN=*
IHUB_GITHUB_TOKEN=${IHUB_GITHUB_TOKEN:-}
ENV
# As install.sh writes it: the owner's URL for the jobs that need it, and the API's login.
cat >"$IHUB_CONF_DIR/owner.env" <<ENV
IHUB_DATABASE_URL=postgresql://ihub:$pg_password@postgres:5432/ihub
IHUB_APP_DB_ROLE=ihub_app
IHUB_APP_DB_PASSWORD=$app_password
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
deploy "$sha_a" build | tee "$work/first.log"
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
# The deploy's migrate job creates every store's schema before the API starts.
grep -q "migrate: .*the API's login ihub_app is up to date" "$work/first.log" ||
  fail "the deploy did not run the migrate job"
[[ $(reader "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'auth'") -ge 5 ]] ||
  fail "the app's account tables are not in PostgreSQL"
[[ $(reader "SELECT count(*) FROM pg_namespace WHERE nspname IN ('auth', 'workspace', 'reporting', 'security')") == 4 ]] ||
  fail "the migrate job did not create every store's schema"
reader "SELECT count(*) FROM auth.users" >/dev/null || fail "the reader cannot read the app's tables"
if reader "CREATE TABLE public.x (i int)" >/dev/null 2>&1; then fail "the reader could create a table"; fi
pass "the app's data is in PostgreSQL; ihub_reader can read it and change nothing"
app_login() { compose exec -T -e PGPASSWORD="$app_password" postgres psql -h 127.0.0.1 -U ihub_app -d ihub -tAc "$1"; }
app_login "SELECT count(*) FROM auth.users" >/dev/null || fail "the API's login cannot read the account tables"
for statement in "CREATE TABLE auth.x (i int)" "DROP TABLE auth.users" "TRUNCATE auth.refresh_tokens" \
  "DELETE FROM reporting.audit_log" "ALTER TABLE reporting.audit_log DISABLE TRIGGER ALL" "CREATE SCHEMA x"; do
  if app_login "$statement" >/dev/null 2>&1; then fail "the API's login could run: $statement"; fi
done
pass "the API connects with its own login, which uses the app's rows and cannot change tables"
[[ $(docker port "$(compose ps -q postgres)" 5432/tcp) == "127.0.0.1:$IHUB_PG_PORT" ]] ||
  fail "PostgreSQL is published beyond localhost"
pass "PostgreSQL listens on the server's localhost only"

# --- 4. The mart loads into PostgreSQL from the api image ---------------------------------------
compose --profile jobs run --rm --no-TTY --entrypoint python warehouse -c \
  "import os; from pathlib import Path; from ihub.warehouse.load import load_mart; \
print(load_mart(Path('/app/data/ihub.duckdb'), os.environ['IHUB_DATABASE_URL'], 'stack-test').total_rows)" >/dev/null
[[ $(reader "SELECT count(*) FROM marts.fact_publication") -gt 0 ]] || fail "the mart did not load"
[[ $(reader "SELECT obj_description('marts'::regnamespace)") == stack-test ]] || fail "the release is not recorded"
if app_login "SELECT count(*) FROM marts.fact_publication" >/dev/null 2>&1; then
  fail "the API's login can read the research mart in PostgreSQL"
fi
pass "the research mart loads into PostgreSQL (as the owner) and the reader can query it"

# --- 4b. Uploads are read safely inside the API container (ADR-033) ----------------------------
# The PDF sandbox must start its child process in the read-only, non-root, capability-free
# container, and photos must come out as WebP.
uploads=$(compose exec -T api python -c "
import io
from PIL import Image
from pypdf import PdfWriter
from ihub.auth.profile import reencode_avatar
from ihub.reporting.pdf_sandbox import SandboxedPdfExtractor
pdf = io.BytesIO(); writer = PdfWriter(); writer.add_blank_page(100, 100); writer.write(pdf)
photo = io.BytesIO(); Image.new('RGB', (900, 600)).save(photo, format='JPEG')
print(SandboxedPdfExtractor()(pdf.getvalue()).pages, reencode_avatar(photo.getvalue())[8:12].decode())
") || fail "the API container could not read an upload"
[[ $uploads == "1 WEBP" ]] || fail "uploads in the API container: expected '1 WEBP', got '$uploads'"
pass "the API container reads PDFs in its sandbox and draws photos again as WebP"

# --- 5. Backup ------------------------------------------------------------------------------
compose --profile jobs run --rm --no-TTY backup >/dev/null
dump=$(find "$IHUB_BACKUP_DIR" -name 'ihub-*.dump' | head -n 1)
[[ -n $dump ]] || fail "no backup was written"
contents=$(docker run --rm -v "$IHUB_BACKUP_DIR:/b:ro" postgres:17-alpine pg_restore --list "/b/$(basename "$dump")")
grep -q 'TABLE DATA marts fact_publication' <<<"$contents" || fail "the backup does not hold the mart"
pass "the backup is a dump pg_restore can read"

# --- 6. A release that is not healthy in time is undone ----------------------------------------
if IHUB_HEALTH_TIMEOUT=1 deploy "$sha_b" build >"$work/failed.log" 2>&1; then
  fail "a release that was not healthy in time was kept"
fi
grep -q "Switching back to ${sha_a:0:12}" "$work/failed.log" || fail "the deploy did not switch back: $(tail "$work/failed.log")"
compose up --detach --wait --wait-timeout 300 >/dev/null
[[ $(running_tag) == "$sha_a" ]] || fail "the previous release is not the one running"
[[ -z $(docker image ls -q "ihub-api:$sha_b") ]] || fail "the failed release's images were kept"
[[ -z $(ls -A "$SRC_TMP") ]] || fail "the failed deploy left source code behind"
curl -fsS "$BASE/healthz" >/dev/null || fail "the previous release is not serving"
pass "an unhealthy release is undone, its images removed, and the previous one serves"

# --- 6b. Only signed images are pulled (ADR-034) -------------------------------------------------
# The running release's images are pushed to a local registry under new commit names: one
# signed with the trusted key, one unsigned, one signed with another key.
sha_c=$(printf 'c%.0s' {1..40})
sha_d=$(printf 'd%.0s' {1..40})
sha_e=$(printf 'e%.0s' {1..40})
registry=localhost:${IHUB_TEST_REGISTRY_PORT:-15000}
docker run --detach --name "$IHUB_PROJECT-registry" -p "127.0.0.1:${registry#*:}:5000" registry:3 >/dev/null
for _ in {1..30}; do
  if curl -fsS "http://$registry/v2/" >/dev/null 2>&1; then break; fi
  sleep 1
done
(cd "$work" && COSIGN_PASSWORD='' cosign generate-key-pair --output-key-prefix trusted >/dev/null 2>&1 &&
  COSIGN_PASSWORD='' cosign generate-key-pair --output-key-prefix other >/dev/null 2>&1) ||
  fail "cosign could not make test keys"
# A signing config that names no services: the test signs with a local key and writes no
# transparency-log entry (cosign 3 refuses --tlog-upload=false in favour of this).
cosign signing-config create --out "$work/offline-signing.json" >/dev/null 2>&1 ||
  fail "cosign could not write an offline signing config"
publish() { # publish <commit> [key]: the running images as <commit>, signed with <key> if given
  local image digest
  for image in ihub-api ihub-web; do
    # A label naming the commit gives each test release its own digest, as a real build does.
    # A signature belongs to a digest, so with one shared digest, signing one test release would
    # sign them all.
    printf 'FROM %s\nLABEL org.opencontainers.image.revision=%s\n' "$image:$sha_a" "$1" |
      docker build --quiet --tag "$registry/$image:$1" - >/dev/null
    docker push --quiet "$registry/$image:$1" >/dev/null
    # The digest the test registry gave it: the image also lists others, such as its local name.
    digest=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' \
      "$registry/$image:$1")
    digest=$(grep -m1 "^$registry/$image@" <<<"$digest") || fail "no registry digest for $image"
    [[ -z ${2:-} ]] || COSIGN_PASSWORD='' cosign sign --yes --key "$work/$2.key" \
      --signing-config "$work/offline-signing.json" --allow-http-registry=true "$digest" \
      >"$work/sign.log" 2>&1 || { cat "$work/sign.log" >&2; fail "cosign could not sign $image"; }
  done
}
publish "$sha_c" trusted
publish "$sha_d"
publish "$sha_e" other
pulled() { IHUB_REGISTRY=$registry IHUB_TEST_COSIGN_KEY=$work/trusted.pub deploy "$@"; }
for refused in "$sha_d" "$sha_e" "$(printf 'f%.0s' {1..40})"; do
  if pulled "$refused" >"$work/refused.log" 2>&1; then fail "a release with no trusted signature was deployed"; fi
  grep -q "not signed by iHub's Images workflow" "$work/refused.log" ||
    fail "the refusal does not say why: $(tail -n 3 "$work/refused.log")"
  [[ $(running_tag) == "$sha_a" ]] || fail "a refused release changed what is running"
done
pass "an unsigned, wrongly signed or missing release is refused and nothing changes"
# Google sign-in's settings travel with the release (Deploy to VM): only the two names.
if GOOGLE_ENV='IHUB_SMTP_HOST=evil.example' pulled "$sha_c" >"$work/refused.log" 2>&1; then
  fail "a release carrying settings other than Google's was deployed"
fi
grep -q "Google sign-in settings sent with the release are malformed" "$work/refused.log" ||
  fail "the refusal of a malformed Google file does not say why: $(tail -n 3 "$work/refused.log")"
[[ $(running_tag) == "$sha_a" ]] || fail "a release with a malformed Google file changed what is running"
pass "a release whose Google sign-in file holds anything else is refused and nothing changes"
google_secret=GOCSPX-stack-test-secret
GOOGLE_ENV=$'IHUB_GOOGLE_CLIENT_ID=stack-test.apps.googleusercontent.com\nIHUB_GOOGLE_CLIENT_SECRET='"$google_secret" \
  pulled "$sha_c" pull | tee "$work/pulled.log"
grep -q "ihub-api:${sha_c:0:12} (sha256:.*, signed)" "$work/pulled.log" || fail "the deploy did not say it pulled a signed image"
! grep -q "Building images" "$work/pulled.log" || fail "a pull deploy built images"
[[ $(running_tag) == "$sha_c" ]] || fail "the signed release is not the one running"
curl -fsS "$BASE/healthz" >/dev/null || fail "the pulled release is not serving"
[[ -z $(ls -A "$SRC_TMP") ]] || fail "the pull deploy left source code behind"
pass "a release signed with the trusted key is pulled by its signed digest and serves"
[[ $(compose exec -T api printenv IHUB_GOOGLE_CLIENT_ID) == stack-test.apps.googleusercontent.com ]] ||
  fail "the API did not get the Google client ID sent with the release"
[[ $(stat -c %a "$IHUB_STACK_DIR/google.env") == 600 ]] || fail "the Google settings file is readable by others"
! grep -q "$google_secret" "$work/pulled.log" || fail "the deploy printed the Google client secret"
login_page=$(curl -fsS "$BASE/login") || fail "the sign-in page does not answer"
grep -q "Sign in with Google" <<<"$login_page" || fail "the sign-in page does not offer Google"
pass "Google sign-in's settings sent with a release reach the API (mode 600, never printed) and the sign-in page offers Google"

# --- 7. GitHub's data refresh -----------------------------------------------------------------
if "$repo/deploy/vm/ihub-deploy" "rm -rf /" </dev/null >/dev/null 2>&1; then
  fail "ihub-deploy accepted a command other than a commit or refresh-data"
fi
"$repo/deploy/vm/ihub-deploy" refresh-data </dev/null
[[ $(cat "$IHUB_DATA_DIR/data/ihub.duckdb.release") == data-* ]] || fail "refresh-data did not install a data release"
[[ $(reader "SELECT obj_description('marts'::regnamespace)") == data-* ]] || fail "refresh-data did not load the release into PostgreSQL"
pass "refresh-data installs the newest data release and loads it; other commands are refused"

# --- 8. The edge holds -------------------------------------------------------------------------
for service in postgres api web nginx; do
  read -r memory cpus pids < <(docker inspect --format '{{.HostConfig.Memory}} {{.HostConfig.NanoCpus}} {{.HostConfig.PidsLimit}}' \
    "$(compose ps -q "$service")")
  ((memory > 0 && cpus > 0 && pids > 0)) || fail "$service has no memory, CPU or process limit ($memory $cpus $pids)"
done
for service in api web; do
  tmpfs=$(docker inspect --format '{{json .HostConfig.Tmpfs}}' "$(compose ps -q "$service")")
  # Every temporary folder, each with "noexec" among its options.
  jq -e 'length > 0 and all(.[]; split(",") | index("noexec"))' <<<"$tmpfs" >/dev/null ||
    fail "$service's temporary folders allow running programs: $tmpfs"
done
pass "every container has memory, CPU and process limits; temporary folders are no-exec"
# docker top needs a PID column to tell the container's processes apart.
processes=$(docker top "$(compose ps -q api)" -o pid,args) || fail "docker top could not list the API's processes"
workers=$(grep -c 'multiprocessing.spawn' <<<"$processes" || true)
((workers == 2)) || fail "the API runs $workers worker processes, not 2: $processes"
pass "the API runs two worker processes"

status() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
[[ $(status -X TRACE "$BASE/") == 405 ]] || fail "Nginx accepts TRACE"
for probe in /.env /.git/config /wp-login.php /index.php /backup.sql /api/health; do
  [[ $(status "$BASE$probe") == 404 ]] || fail "Nginx passes on $probe"
done
headers=$(curl -fsS -D - -o /dev/null "$BASE/nginx-health")
grep -qi '^x-request-id: [0-9a-f]\{32\}' <<<"$headers" ||
  fail "responses carry no request ID"
pass "Nginx refuses odd methods and probes, and gives every response a request ID"

# A client that never finishes its headers (slowloris) is cut off within client_header_timeout.
started=$SECONDS
exec 3<>"/dev/tcp/127.0.0.1/$IHUB_HTTP_PORT"
printf 'GET / HTTP/1.1\r\nHost: localhost\r\n' >&3
timeout 30 cat <&3 >/dev/null || fail "Nginx kept a slow client's connection open for 30 s"
exec 3<&-
(((SECONDS - started) <= 15)) || fail "Nginx took $((SECONDS - started)) s to drop a slow client"
pass "a client that sends its headers too slowly is cut off after $((SECONDS - started)) s"

# 200 page requests at once: the burst allowance passes, the rest are refused with 429.
codes=$(for _ in {1..200}; do printf 'url = "%s/healthz"\noutput = "/dev/null"\n' "$BASE"; done |
  curl -s --parallel --parallel-max 50 -K - -w '%{http_code}\n' 2>/dev/null || true)
refused=$(grep -c '^429$' <<<"$codes" || true)
served=$(grep -c '^200$' <<<"$codes" || true)
((refused >= 50 && served >= 80)) || fail "a burst of 200 requests: $served served, $refused refused"
grep -q 'limiting requests, excess: [0-9.]* by zone "ihub_pages", client: ' "$IHUB_LOG_DIR/edge/error.log" ||
  fail "refused requests are not logged where fail2ban reads them"
pass "a burst of 200 requests: $served served, $refused refused with 429 and logged for fail2ban"
for _ in {1..15}; do status "$BASE/export/publications"; echo; done >"$work/export.codes"
grep -q '^429$' "$work/export.codes" || fail "15 exports in a row were all let through"
pass "exports have their own, stricter limit"
sleep 6 # the per-address allowance refills before anything else asks

# --- 9. HTTPS ----------------------------------------------------------------------------------
cert="$repo/deploy/vm/ihub-cert"
if "$cert" issue 102.210.96.160 admin@example.org >"$work/cert.log" 2>&1; then fail "ihub-cert accepted an address"; fi
grep -q '102-210-96-160.sslip.io' "$work/cert.log" || fail "ihub-cert does not suggest the sslip.io name: $(cat "$work/cert.log")"
[[ $("$cert" status) == "no certificate yet"* ]] || fail "ihub-cert status does not say there is no certificate"
renewal=$("$cert" renew)
grep -q 'no certificate yet' <<<"$renewal" || fail "ihub-cert renew did something without a certificate"
pass "ihub-cert refuses addresses and changes nothing before there is a certificate"

token=$(openssl rand -hex 8)
printf '%s\n' "$token" >"$IHUB_DATA_DIR/acme/.well-known/acme-challenge/$token"
[[ $(curl -fsS "$BASE/.well-known/acme-challenge/$token") == "$token" ]] || fail "Nginx does not serve the challenge folder"
pass "Nginx serves Let's Encrypt's challenge folder on port 80"

# A self-signed certificate for localhost, where ihub-cert would put Let's Encrypt's.
live=$IHUB_DATA_DIR/letsencrypt/live/ihub
mkdir -p "$live"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=localhost -addext subjectAltName=DNS:localhost \
  -keyout "$live/privkey.pem" -out "$live/fullchain.pem" 2>/dev/null
chmod 644 "$live/privkey.pem"
printf 'localhost\n' >"$IHUB_DATA_DIR/letsencrypt/ihub-domain"
compose up --detach --force-recreate --wait --wait-timeout 120 nginx >/dev/null
tls=(--resolve "localhost:$IHUB_HTTPS_PORT:127.0.0.1" --cacert "$live/fullchain.pem")
secure_base=https://localhost:$IHUB_HTTPS_PORT
health=$(curl -fsS "${tls[@]}" "$secure_base/healthz") || fail "the app does not answer over HTTPS"
[[ $(jq -r .mart_available <<<"$health") == true ]] || fail "the app over HTTPS cannot read the mart: $health"
headers=$(curl -fsS "${tls[@]}" -D - -o /dev/null "$secure_base/login")
grep -qi '^strict-transport-security: max-age=63072000' <<<"$headers" || fail "HTTPS responses carry no HSTS header"
grep -qi "^content-security-policy: default-src 'self'; script-src 'self' 'nonce-[A-Za-z0-9+/=]\{24\}' 'strict-dynamic'" \
  <<<"$headers" || fail "pages carry no nonce-based Content-Security-Policy: $headers"
for name in x-frame-options x-content-type-options referrer-policy permissions-policy; do
  [[ $(grep -ci "^$name:" <<<"$headers") == 1 ]] || fail "$name is not sent exactly once: $headers"
done
grep -qi '^x-frame-options: DENY' <<<"$headers" || fail "pages may be framed"
second=$(curl -fsS "${tls[@]}" -D - -o /dev/null "$secure_base/login" | grep -i '^content-security-policy:')
[[ $second != $(grep -i '^content-security-policy:' <<<"$headers") ]] || fail "two pages got the same script nonce"
forged=$(curl -s "${tls[@]}" -o /dev/null -w '%{http_code}' -X POST -H 'Origin: https://evil.example' \
  -H 'Sec-Fetch-Site: cross-site' --data 'email=a@b.org' "$secure_base/auth/email")
[[ $forged == 403 ]] || fail "a cross-site form POST got $forged, not 403"
[[ $(curl -s "${tls[@]}" -o /dev/null -w '%{http_code}' "$secure_base/foundations") == 404 ]] ||
  fail "a design preview is reachable in production"
pass "pages carry a fresh CSP nonce and each security header once; cross-site POSTs and previews are refused"
[[ $(curl -s "${tls[@]}" -o /dev/null -w '%{http_version}' --http2 "$secure_base/login") == 2 ]] || fail "HTTP/2 is off"
pass "with a certificate the app answers over HTTPS, with HSTS and HTTP/2"

redirect=$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' "$BASE/publications?year=2024")
[[ $redirect == "301 https://localhost/publications?year=2024" ]] || fail "port 80 does not redirect to HTTPS: $redirect"
[[ $(curl -fsS "$BASE/.well-known/acme-challenge/$token") == "$token" ]] || fail "renewals cannot reach the challenge folder"
[[ $(curl -fsS "$BASE/nginx-health") == ok ]] || fail "the health check stopped answering on port 80"
pass "port 80 redirects to HTTPS, except for renewals and the health check"

for version in 1.2 1.3; do
  curl -fsS "${tls[@]}" --tlsv"$version" --tls-max "$version" -o /dev/null "$secure_base/nginx-health" ||
    fail "TLS $version is refused"
done
nginx_config=$(compose exec -T nginx nginx -T 2>/dev/null)
grep -q '^ssl_protocols TLSv1.2 TLSv1.3;' <<<"$nginx_config" ||
  fail "Nginx allows TLS versions older than 1.2"
pass "TLS 1.2 and 1.3 only"

"$cert" renew >/dev/null || fail "ihub-cert renew failed"
curl -fsS "${tls[@]}" -o /dev/null "$secure_base/nginx-health" || fail "Nginx stopped serving HTTPS after the renewal's reload"
pass "a renewal runs certbot and reloads Nginx, which keeps serving HTTPS"

# --- 10. Private files untouched -------------------------------------------------------------
[[ $(private_files) == "$private_before" ]] ||
  fail "the private files changed during deploys, the data load, the backup or the rollback"
pass "the private files are exactly as they were before"

printf '\nAll container deploy checks passed.\n'
