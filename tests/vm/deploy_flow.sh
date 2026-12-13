#!/usr/bin/env bash
# End-to-end test of the VM scripts (ADR-023): deploy.sh, ssh-deploy.sh, refresh-data.sh and
# backup.sh, run for real against stand-ins for uv, npm, systemctl, Python and GitHub. A small
# HTTP server answers /healthz from the live release and the live data, so a release or a
# data file can be made "unhealthy" on purpose. From the repository root:
#
#   docker run --rm -v "$PWD:/src:ro" -e IHUB_TEST_CONTAINER=1 ubuntu:22.04 \
#     bash /src/tests/vm/deploy_flow.sh
#
# It adds a user and replaces /usr/bin/systemctl, so it refuses to run outside a container.
set -euo pipefail

if [[ ${IHUB_TEST_CONTAINER:-} != 1 || ! (-f /.dockerenv || -f /run/.containerenv) ]]; then
  echo "run this only in a throwaway container (see the comment at the top)" >&2
  exit 2
fi
readonly SRC=/src
readonly SCRIPTS=$SRC/deploy/vm
readonly FAKE_GITHUB=/fake-github
readonly DATA=/var/lib/ihub
failures=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() {
  printf 'FAIL  %s\n' "$*"
  failures=$((failures + 1))
}
check() { # check "<description>" <command...>
  local description=$1
  shift
  if "$@"; then pass "$description"; else fail "$description"; fi
}
fails() { ! "$@"; }
section() { printf '\n--- %s\n' "$*"; }
# Runs a script as ihub, as systemd and the deploy key do; its output is indented.
as_ihub() {
  local status=0
  # The log belongs to root, which runs this test; only the command runs as ihub.
  # shellcheck disable=SC2024
  sudo -u ihub -H env IHUB_HEALTH_TIMEOUT=6 "$@" >/tmp/out.log 2>&1 || status=$?
  sed 's/^/        | /' /tmp/out.log
  return "$status"
}
live() { cat /opt/ihub/current/REVISION 2>/dev/null; }
release_exists() { [[ -d /opt/ihub/releases/$1 ]]; }

# --- Set-up ---------------------------------------------------------------------------------
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends git curl ca-certificates jq sudo python3 sqlite3 \
  >/dev/null
useradd --system --user-group --home-dir /opt/ihub --create-home --shell /bin/bash ihub
install -d -o ihub -g ihub /opt/ihub/releases "$DATA" /var/backups/ihub
echo 'ihub ALL=(root) NOPASSWD: /usr/bin/systemctl restart ihub-api.service, /usr/bin/systemctl restart ihub-web.service' \
  >/etc/sudoers.d/ihub
sudo -u ihub git config --global --add safe.directory '*'

# uv: makes the release's Python, which "reads" a data file when the file says "readable".
cat >/usr/local/bin/uv <<'STUB'
#!/bin/sh
mkdir -p .venv/bin
cat >.venv/bin/python <<'PY'
#!/bin/sh
for arg in "$@"; do last=$arg; done
grep -q readable "$last"
PY
chmod +x .venv/bin/python
STUB
# npm: "builds" web/HEALTH into the standalone server; a release whose HEALTH says
# "buildfail" fails to build.
cat >/usr/local/bin/npm <<'STUB'
#!/bin/sh
case "$*" in
  ci*) mkdir -p node_modules ;;
  "run build")
    grep -q buildfail HEALTH && exit 1
    mkdir -p .next/standalone/.next .next/static .next/cache
    cp HEALTH .next/standalone/server.js ;;
esac
STUB
cat >/usr/bin/systemctl <<'STUB'
#!/bin/sh
echo "$*" >>/tmp/systemctl.log
STUB
# curl: GitHub's API and downloads come from /fake-github; everything else is real.
cat >/usr/local/bin/curl <<'STUB'
#!/bin/sh
for arg in "$@"; do last=$arg; done
case "$last" in
  https://api.github.com/*) cat /fake-github/releases.json ;;
  https://github.com/*/releases/download/*)
    tag=$(echo "$last" | sed 's|.*/download/\([^/]*\)/.*|\1|')
    previous=""
    for arg in "$@"; do [ "$previous" = --output ] && out=$arg; previous=$arg; done
    cp "/fake-github/$tag" "$out" ;;
  *) exec /usr/bin/curl "$@" ;;
esac
STUB
chmod 755 /usr/local/bin/uv /usr/local/bin/npm /usr/bin/systemctl /usr/local/bin/curl

# Healthy when the live release says "healthy" and the live data does not say "crash".
cat >/tmp/health.py <<'PY'
import http.server
from pathlib import Path

class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        server = Path("/opt/ihub/current/web/.next/standalone/server.js")
        data = Path("/var/lib/ihub/ihub.duckdb")
        ok = server.exists() and "healthy" in server.read_text()
        ok = ok and not (data.exists() and "crash" in data.read_text())
        self.send_response(200 if ok else 503)
        self.end_headers()
        body = '{"status":"ok","mart_available":true}' if ok else '{"status":"degraded"}'
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass

http.server.HTTPServer(("127.0.0.1", 3000), Health).serve_forever()
PY
python3 /tmp/health.py &
sleep 1

# A data release on the fake GitHub: publish <tag> <content> [<digest to publish instead>].
mkdir -p "$FAKE_GITHUB"
echo '[]' >"$FAKE_GITHUB/releases.json"
publish() {
  local tag=$1 content=$2 digest
  printf '%s\n' "$content" >"$FAKE_GITHUB/$tag"
  digest="${3:-sha256:$(sha256sum "$FAKE_GITHUB/$tag" | cut -d' ' -f1)}"
  jq --arg tag "$tag" --arg digest "$digest" --arg at "$(date -u +%FT%T.%NZ)" \
    '. + [{tag_name: $tag, created_at: $at, assets: [{name: "ihub.duckdb", digest: $digest}]}]' \
    "$FAKE_GITHUB/releases.json" >/tmp/releases.json
  mv /tmp/releases.json "$FAKE_GITHUB/releases.json"
}
data_is() { grep -qx "$1" "$DATA/ihub.duckdb"; }
stamp_is() { [[ "$(cat "$DATA/ihub.duckdb.release")" == "$1" ]]; }

# The "GitHub" repository: the real deploy scripts plus web/HEALTH. commit <HEALTH> <message>.
git init -q -b main /origin
git -C /origin config user.email test@example.org
git -C /origin config user.name Test
mkdir -p /origin/deploy /origin/web/public
cp -r "$SCRIPTS" /origin/deploy/vm
touch /origin/web/public/robots.txt
commit() {
  printf '%s\n' "$1" >/origin/web/HEALTH
  git -C /origin add -A
  git -C /origin commit -qm "$2"
  git -C /origin rev-parse HEAD
}
sudo -u ihub git init -q --bare /opt/ihub/repo.git
sudo -u ihub git -C /opt/ihub/repo.git remote add origin /origin
sudo -u ihub git -C /opt/ihub/repo.git config remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*'

# --- deploy.sh --------------------------------------------------------------------------------
section "First deploy also downloads the data"
publish data-2026-12-07 "readable v1"
a=$(commit healthy "release A")
check "deploy of A succeeds" as_ihub "$SCRIPTS/deploy.sh" "$a"
check "A is live" [ "$(live)" = "$a" ]
check "the data was downloaded and checked" data_is "readable v1"
check "the data release is recorded" stamp_is data-2026-12-07
check "build-only folders are removed" [ ! -e "/opt/ihub/releases/$a/web/node_modules" ]
check "both services were restarted" grep -q "restart ihub-web.service" /tmp/systemctl.log

section "An unhealthy release is switched back"
b=$(commit broken "release B")
check "deploy of B fails" fails as_ihub "$SCRIPTS/deploy.sh" "$b"
check "A is live again" [ "$(live)" = "$a" ]

section "A failed build leaves no release behind"
c=$(commit buildfail "release C")
check "deploy of C fails" fails as_ihub "$SCRIPTS/deploy.sh" "$c"
check "no folder for C" fails release_exists "$c"
check "A is still live" [ "$(live)" = "$a" ]

section "A branch name means the newest commit on that branch"
d=$(commit healthy-d "release D")
check "deploy of main succeeds" as_ihub "$SCRIPTS/deploy.sh" main
check "D is live" [ "$(live)" = "$d" ]

section "A rollback reuses the earlier build"
check "deploy of A succeeds" as_ihub "$SCRIPTS/deploy.sh" "$a"
check "the build was reused" grep -q "reusing" /tmp/out.log
check "A is live" [ "$(live)" = "$a" ]

section "Old releases are removed"
for name in e f g; do
  commit "healthy-$name" "release $name" >/dev/null
  as_ihub "$SCRIPTS/deploy.sh" main >/dev/null
  sleep 1 # distinct folder times
done
count=$(find /opt/ihub/releases -mindepth 1 -maxdepth 1 -type d | wc -l)
check "at most four releases are kept ($count)" [ "$count" -le 4 ]
check "the live release is kept" release_exists "$(live)"

section "Refusals"
check "a ref with shell characters is refused" fails as_ihub "$SCRIPTS/deploy.sh" 'main;id'
check "an unknown ref is refused" fails as_ihub "$SCRIPTS/deploy.sh" no-such-branch
check "deploy.sh refuses to run as root" fails "$SCRIPTS/deploy.sh" main

section "The deploy key's forced command deploys the commit it is sent"
check "ssh-deploy.sh deploys D" \
  sudo -u ihub -H env IHUB_HEALTH_TIMEOUT=6 SSH_ORIGINAL_COMMAND="$d" /opt/ihub/current/deploy/vm/ssh-deploy.sh
check "D is live" [ "$(live)" = "$d" ]
check "signing in without naming a commit deploys nothing" fails \
  sudo -u ihub -H env SSH_ORIGINAL_COMMAND= /opt/ihub/current/deploy/vm/ssh-deploy.sh
check "D is still live" [ "$(live)" = "$d" ]
check "ssh-deploy.sh refuses a command" fails \
  sudo -u ihub -H env SSH_ORIGINAL_COMMAND='rm -rf /' /opt/ihub/current/deploy/vm/ssh-deploy.sh

# --- refresh-data.sh ------------------------------------------------------------------------
refresh=/opt/ihub/current/deploy/vm/refresh-data.sh
section "Data refresh"
check "nothing new: it stops early" as_ihub "$refresh"
check "it said so" grep -q "already on data-2026-12-07" /tmp/out.log

publish data-2026-12-14 "readable v2" "sha256:$(printf '0%.0s' {1..64})"
check "a download that does not match its SHA-256 is refused" fails as_ihub "$refresh"
check "the data is unchanged" data_is "readable v1"
check "the bad download was discarded" fails compgen -G "$DATA/*.part"

publish data-2026-12-21 "not a database"
check "data the app cannot read is refused" fails as_ihub "$refresh"
check "the data is unchanged" data_is "readable v1"

publish data-2026-12-28 "readable but crash"
check "data that leaves the API unhealthy is rolled back" fails as_ihub "$refresh"
check "the previous data is back" data_is "readable v1"
check "the previous release is recorded" stamp_is data-2026-12-07

publish data-2027-01-04 "readable v3"
check "good data goes live" as_ihub "$refresh"
check "the new data is live" data_is "readable v3"
check "the old data is kept as .previous" grep -qx "readable v1" "$DATA/ihub.duckdb.previous"
check "the API was restarted" grep -q "restart ihub-api.service" /tmp/systemctl.log

# --- backup.sh ------------------------------------------------------------------------------
section "Backups"
sudo -u ihub sqlite3 "$DATA/auth.sqlite" "CREATE TABLE users(email TEXT); INSERT INTO users VALUES ('a@example.org');"
sudo -u ihub install -d /var/backups/ihub/2026-11-01T013000Z /var/backups/ihub/2026-12-01T013000Z.partial
touch -d '30 days ago' /var/backups/ihub/2026-11-01T013000Z
check "a backup succeeds" as_ihub /opt/ihub/current/deploy/vm/backup.sh
latest=$(find /var/backups/ihub -mindepth 1 -maxdepth 1 -type d -name '*Z' | sort | tail -1)
check "the copy has the data" [ "$(sqlite3 "$latest/auth.sqlite" 'SELECT email FROM users')" = a@example.org ]
check "only the stores that exist are copied" [ "$(find "$latest" -type f | wc -l)" -eq 1 ]
check "the copy is private (600)" [ "$(stat -c %a "$latest/auth.sqlite")" = 600 ]
check "backups older than 14 days are removed" [ ! -e /var/backups/ihub/2026-11-01T013000Z ]
check "leftovers of a failed backup are removed" [ ! -e /var/backups/ihub/2026-12-01T013000Z.partial ]
check "a bad IHUB_BACKUP_DAYS is refused" fails \
  sudo -u ihub -H env IHUB_BACKUP_DAYS=0 /opt/ihub/current/deploy/vm/backup.sh

printf '\n'
if ((failures)); then
  printf '%d check(s) failed\n' "$failures"
  exit 1
fi
echo "All checks passed"
