# Deployment

iHub runs on one Ubuntu virtual machine, in Docker containers, with PostgreSQL. It is the only place the app runs: Google Cloud Run was retired on December 14, 2026 ([ADR-025](decisions/ADR-025-retire-cloud-run.md), which also says how to bring it back). The design is in [ADR-024](decisions/ADR-024-containers-and-postgresql-on-the-vm.md) and [ADR-034](decisions/ADR-034-images-built-in-ci-signed-and-pulled.md). Every merge to `main` goes live on the server by itself once CI has passed and its images are built, scanned and signed.

- **Live app:** http://102.210.96.160 (HTTPS needs a domain name; see "HTTPS and Google sign-in")

```
browser ──► nginx :80 ──► web (Next.js :8080) ──► api (FastAPI :8000) ──► postgres (accounts, dashboards, reporting, marts)
                                                        └── /var/lib/ihub/data/ihub.duckdb (read-only)
DBeaver ──ssh tunnel──► 127.0.0.1:5432 (postgres, read-only login ihub_reader)

merge to main ──► CI passes ──► Images: build, SBOM, Trivy, push to ghcr.io, cosign sign
    ──► Deploy to VM ──ssh: commit + source .tar.gz──► ihub-deploy on the VM:
    unpack the configuration ──► cosign verify, pull ihub-api and ihub-web by signed digest ──► compose up --wait
    ──► healthy? keep : start the previous release again ──► delete the source and old images
Pipeline published a data release ──ssh: refresh-data──► ihub-deploy: newest release, checked, swapped in,
    loaded into PostgreSQL (ihub-data.timer does the same daily at 05:00 UTC, in case that failed)
Every day 01:30 UTC  ihub-backup.timer: pg_dump of the whole database, checked, 14 days kept
```

No source code stays on the server: only Docker images, containers, the settings, the data and the backups.

| On the server | What it holds |
|---|---|
| `/opt/ihub/README.md` | a map of the server, like this table (from `deploy/vm/SERVER_README.md`) |
| `/opt/ihub/stack` | the live `compose.yaml`, Nginx and PostgreSQL configuration, and `.env` naming the live commit |
| `/usr/local/bin/ihub-status` | `sudo ihub-status`: what is running, on one screen |
| `/usr/local/sbin/ihub-deploy` | the command GitHub's key may run, and nothing else: deploy a commit, or `refresh-data` |
| Docker volume `ihub_pgdata` | PostgreSQL's data |
| `/var/lib/ihub/data` | `ihub.duckdb` (and `.previous`, `.release`) |
| `/var/lib/ihub/private` | private files (staff roster, student extracts); mode 700 |
| `/var/backups/ihub` | daily database dumps (root only) |
| `/etc/ihub/api.env`, `web.env`, `postgres.env`, `owner.env` | settings and secrets (root-owned, readable by the `ihub` group only); `owner.env` holds the database owner's URL, used only by the `migrate` and `warehouse` jobs |

Requirements: Ubuntu 22.04 or 24.04, 2 vCPUs, 4 GB of memory (the installer adds swap below that; a fallback web build on the server needs about 2 GB), 20 GB of disk.

## 1. Sign in to the server with a key

Never share a server password in a chat, an issue or a commit; if one was shared, change it with `passwd`. From your own computer:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/ihub_vm                     # set a passphrase
ssh-copy-id -i ~/.ssh/ihub_vm.pub -p <ssh port> <admin user>@<server IP>
ssh-add ~/.ssh/ihub_vm
ssh -p <ssh port> <admin user>@<server IP>
```

## 2. Install (once; safe to repeat)

Make the key GitHub will deploy with (on your computer; no passphrase, it will live in a GitHub secret): `ssh-keygen -t ed25519 -N "" -C github-deploy -f ihub_deploy`. On the server:

```bash
curl -fsSLO https://raw.githubusercontent.com/DataLab-UNZA/ihub-data-analytics-platform/main/deploy/vm/install.sh
sudo bash install.sh \
  --public-url http://<server IP> \
  --admins "you@unza.zm,colleague@unza.zm" \
  --deploy-key "ssh-ed25519 AAAA... github-deploy"   # the one line in ihub_deploy.pub
```

It installs Docker Engine and Compose from Docker's signed repository; creates the `ihub` user (allowed to use Docker, no password) and the folders above; writes `/etc/ihub/*.env`, generating the PostgreSQL passwords and the sign-in secret on the server and keeping any value already there; installs the deploy command, the deploy key (forced to run it, nothing else) and the data and backup timers; hardens the server with `ihub-harden` (see "Server hardening" below); deploys `main` (or `--ref <commit or branch>`); and loads the newest data release.

**What a deploy does not change.** A deploy replaces the containers and `compose.yaml` only. The command GitHub's key runs (`ihub-deploy`), the timers, the hardening and the settings are installed by `install.sh`. After a merge that changes `deploy/vm/install.sh`, `deploy/vm/ihub-deploy` or `deploy/vm/ihub-harden`, download `install.sh` again as above and run `sudo bash install.sh` with no options: it keeps every setting, the deploy key, the data and the private files.

**Moving from the native install (ADR-023).** The same command does it: it stops and removes the `ihub-api`, `ihub-web`, data and backup services and the server's own Nginx, deletes the releases, the Git clone and uv, moves `ihub.duckdb` to `/var/lib/ihub/data`, and keeps the old SQLite stores in `/var/lib/ihub/native` (root only). The existing `api.env` (SMTP, admins) is kept. Accounts start afresh in PostgreSQL: people sign in again, and `--admins` addresses become admins again.

## 3. Settings

```bash
sudo nano /etc/ihub/api.env
cd /opt/ihub/stack && sudo -u ihub docker compose up -d --force-recreate api web
```

Fill in the SMTP settings (the mailbox that sends sign-in codes). Keep `IHUB_REQUIRE_SIGN_IN` and `IHUB_REPORTING_ENABLED` the same in `api.env` and `web.env`. `IHUB_DATABASE_URL` is written by the installer; leave it as it is. It uses the API's own login, `ihub_app`, which can read and change the app's rows but cannot create, alter or drop tables ([ADR-032](decisions/ADR-032-least-privilege-for-data.md)). The owner's URL is in `owner.env`.

## 4. Browsing the data with DBeaver

PostgreSQL listens on the server's own `127.0.0.1:5432` only; reach it through SSH. In DBeaver, **New connection → PostgreSQL**:

- **Main:** host `127.0.0.1`, port `5432`, database `ihub`, user `ihub_reader`, password = `IHUB_READER_PASSWORD` from `sudo cat /etc/ihub/postgres.env` (read it on the server; never paste it in chats or issues).
- **SSH tab:** use SSH tunnel; host = the server IP, port = the SSH port, user = your admin user, authentication = public key (`~/.ssh/ihub_vm`).

`ihub_reader` can read everything and change nothing (`pg_read_all_data`, read-only transactions). What is there:

| Schema | Contents |
|---|---|
| `marts` | the research star schema (`fact_publication`, `fact_authorship`, `dim_*`, `bridge_*`), loaded from the week's data release; the release is the schema's comment |
| `meta` | pipeline run information from the same release |
| `auth` | users, roles, sign-in audit log (personal data: handle with care) |
| `workspace` | saved charts and dashboards (appears when the first one is saved) |
| `reporting` | quarterly reporting entries, assignments and the append-only audit log (only with `IHUB_REPORTING_ENABLED=true`) |

Without DBeaver: `ssh -p <port> -L 5432:127.0.0.1:5432 <admin>@<server IP>`, then connect any client to `localhost:5432`.

## 5. Deploys from GitHub

`Deploy to VM` (`.github/workflows/deploy-vm.yml`) deploys every merge to `main` once CI has passed on it (a red CI deploys nothing), or any commit by hand (Actions → Deploy to VM → Run workflow; an older commit rolls back). It skips itself until `VM_HOST` is set. Settings, in GitHub → **Settings → Secrets and variables → Actions**:

- variables: `VM_HOST` = the server IP (or domain), `VM_SSH_PORT` = the SSH port, optionally `VM_PUBLIC_URL`;
- secrets: `VM_SSH_KEY` = the contents of `ihub_deploy` (the private key), `VM_SSH_KNOWN_HOSTS` = the output of `ssh-keyscan -p <ssh port> <server IP>`.

Then delete `ihub_deploy` from your computer.

### The workflows

| Workflow | When it runs | What it does |
|---|---|---|
| `CI` (`ci.yml`) | every PR and push to `main` | ruff and pytest (SQLite and PostgreSQL), `npm run lint`, `npm test` and `npm run build` for `web/`, shellcheck and the container deploy test (`tests/vm/stack_test.sh`); must pass before a PR can merge |
| `Images` (`images.yml`) | push to `main` once CI passes; Mondays 04:23 UTC; by hand | builds the api and web images, lists their contents (SBOM), stops on any fixable CRITICAL vulnerability (Trivy), pushes them to `ghcr.io/datalab-unza` and signs them with cosign ([ADR-034](decisions/ADR-034-images-built-in-ci-signed-and-pulled.md)) |
| `Deploy to VM` (`deploy-vm.yml`) | once Images succeeds; by hand (tick **build** to build on the server instead) | sends the commit to the server, which checks the signatures, pulls the images and starts them (below) |
| `Pipeline` (`pipeline.yml`) | Mondays 02:00 UTC (GitHub often starts it hours late); by hand | runs `python -m ihub.ingest` and `dbt build`, publishes `ihub.duckdb` as the release `data-YYYY-MM-DD` (keeps the 5 newest), then asks the server to install it (`refresh-data`) |
| `Context pack` (`context-pack.yml`) | every push to `main`, issue changes; by hand | rebuilds the context pack for Claude chats and publishes it on the `context-pack` release |

### Pausing the weekly refresh

Before a demonstration nobody wants the Monday refresh to run and possibly fail. On a computer where `gh` is signed in to an account that may change the repository's variables:

```bash
python scripts/pipeline_pause.py pause                  # skip scheduled runs up to and including the coming Monday
python scripts/pipeline_pause.py pause --until 2026-12-28
python scripts/pipeline_pause.py status
python scripts/pipeline_pause.py resume                 # turn it back on now
```

The Pipeline's first job (`gate`) reads the variable. A scheduled run is skipped up to and including the date, and the pause ends by itself the day after, so it cannot be forgotten. A run started by hand (Actions → Pipeline → Run workflow) is never held back. The server keeps serving the data release it already has: its daily `ihub-data.timer` only installs the newest release, and a paused week publishes none.

### Where settings and secrets live

| Name | Kind | Used by |
|---|---|---|
| `VM_HOST`, `VM_SSH_PORT`, `VM_PUBLIC_URL` | repository **variables** | Deploy to VM, Pipeline |
| `VM_SSH_KEY`, `VM_SSH_KNOWN_HOSTS` | repository **secrets** | Deploy to VM, Pipeline |
| `OPENALEX_MAILTO`, `UNZA_STAFF_LIST_URL` | repository **variables** | Pipeline |
| `PIPELINE_PAUSED_UNTIL` | repository **variable**, set and cleared with `scripts/pipeline_pause.py` (a date; absent normally) | Pipeline |
| `OPENALEX_API_KEY`, `ORCID_CLIENT_ID`, `ORCID_CLIENT_SECRET`, `OJS_API_TOKEN` | **secrets of the `pipeline` environment** (runs on `main` only) | Pipeline |
| sign-in, mail and database settings (`IHUB_*`) | `/etc/ihub/api.env`, `web.env`, `postgres.env` **on the server** (section 3) | the containers |

The `GCP_*` and `IHUB_*` variables and secrets still in GitHub, and its `production` environment, were used only by Cloud Run. They are kept on purpose so that Cloud Run can be brought back (ADR-025); nothing reads them now. Every name is also in `.env.example` for local use.

### How a deploy works

1. The runner checks out the commit and sends `git archive <commit> | gzip` over SSH, with the commit as the SSH command. The deploy key's `authorized_keys` entry forces `/usr/local/sbin/ihub-deploy` and sets `restrict` (no shell, forwarding or terminal).
2. `ihub-deploy` checks the commit name, unpacks the source into a private temporary folder and runs that commit's `deploy/vm/deploy.sh`. The folder is deleted when it ends, whether the deploy worked or not.
3. `deploy.sh` gets `ihub-api:<commit>` and `ihub-web:<commit>` while the live containers keep serving. By default it runs `cosign verify` on `ghcr.io/datalab-unza/<image>:<commit>`, which must be signed by the Images workflow on `main` of this repository for this commit, then pulls the image by the digest that was signed. A missing or unsigned image stops the deploy before anything changes. With `build` (Run workflow with **build** ticked, or a server without cosign) it builds them with iHub's own BuildKit builder instead, which is slow.
4. It installs the new `compose.yaml` and configuration (keeping the live one aside), runs `docker compose up --wait`, and waits up to `IHUB_HEALTH_TIMEOUT` seconds (300) for every container's health check.
5. Healthy: it deletes every other `ihub-*` image and empties the build cache, if there is one. Not healthy: it prints the containers' last log lines, starts the previous release again, deletes the new images, and fails, so the GitHub run is red.

## Server hardening

`install.sh` runs `/usr/local/sbin/ihub-harden` (ADR-028, module M1 of `docs/hardening/PLAN.md`); it is safe to run again with `sudo ihub-harden`. It:

- installs security updates every day (unattended-upgrades);
- sets the kernel against SYN floods, spoofed addresses and ICMP redirects (`/etc/sysctl.d/60-ihub.conf`);
- turns off root and empty-password SSH sign-in, and allows 4 tries per connection and 30 s to sign in (`/etc/ssh/sshd_config.d/10-ihub.conf`);
- opens only SSH (rate-limited), 80 and 443 in the firewall;
- runs fail2ban: an address is banned for an hour after 5 failed SSH sign-ins, or 60 requests refused by Nginx, in 10 minutes. Nginx's bans go in Docker's `DOCKER-USER` chain, because Nginx runs in a container.

**SSH keys only.** Once you sign in with a key (section 1), run `sudo ihub-harden --ssh-keys-only` to turn password sign-in off. It refuses, and leaves passwords on, if your account has no key yet. `sudo ihub-harden --ssh-passwords` turns passwords back on.

**fail2ban.** `sudo fail2ban-client status sshd` (or `ihub-edge`) lists the bans. `sudo fail2ban-client set ihub-edge unbanip <address>` lifts one. Ranges that must never be banned, such as UNZA's own, go in `/etc/ihub/trusted-cidrs`, one per line; then run `sudo ihub-harden`.

**Limits inside the stack.**
- **Nginx** (`deploy/vm/nginx/common.conf` and `app.inc`):
  - 15 requests a second per address, in bursts of up to 80. The web app's static files don't count.
  - 30 a minute for exports, Explore queries and PDF reading.
  - 20 a minute for sign-in.
  - 50 connections per address.
  - Clients that send their headers or body too slowly are cut off after 10 to 15 s.
  - Over a limit, the answer is 429.

  The limits are set high because a whole campus can share one address.
- **Containers:** each has a ceiling on memory, CPU and processes, and its temporary folders cannot run programs (`compose.yaml`).
- **API:** two worker processes. Beyond 64 requests at once, each worker answers 503 at once instead of queuing.
- **The app's own limits** ([ADR-030](decisions/ADR-030-rate-limits-and-lockout-in-the-app.md)): sign-in, token refresh, exports and Explore queries are also limited inside the API, per address or per signed-in session. The counters are in PostgreSQL (schema `security`). An address that enters 10 wrong codes in a day is locked for at least 30 minutes; it is told by email, and Administration → Audit shows a `sign_in_locked` event. Refused calls are logged by the API as `security event rate_limited` (`dc logs api | grep "security event"`).
- **Two-step sign-in** ([ADR-031](decisions/ADR-031-two-step-sign-in.md)): administrators, executives and unit heads need an authenticator app for users, student records, named staff and reporting oversight. After the first deploy with it, each of them opens **My account → Two-step sign-in**, scans the QR code and saves the recovery codes. A lost phone: a recovery code, or another administrator's **Reset** on Users & roles. `IHUB_REQUIRE_SECOND_FACTOR=false` in `api.env` switches the requirement off. Rotating `IHUB_AUTH_SECRET` makes everyone set the app up again.
- **Least privilege for data** ([ADR-032](decisions/ADR-032-least-privilege-for-data.md)): every deploy first runs the `migrate` job as the database owner. It creates the tables and the API's login `ihub_app` and resets its grants (lines starting `migrate:` in the deploy log). The API cannot create, alter or drop tables, change the audit logs or read the mart copy. A server installed before this change keeps the owner's login for the API until `sudo ./install.sh` is run once more, which then moves `api.env` to `ihub_app`. Needs Compose 2.24 or later.
- **Uploads** ([ADR-033](decisions/ADR-033-upload-safety.md)): profile photos are drawn again as small WebP images, so nothing but the pixels is kept, and an image over 50 megapixels is refused. Each PDF is read by a separate process limited to 512 MB, 10 s of CPU and 15 s in all, one at a time per API worker. A PDF that breaks a limit is logged by the API as `PDF reader stopped` (`dc logs api | grep "PDF reader"`); staff are asked to enter the details by hand.
- **Browser protections** (M4, ADR-028): every page carries a Content-Security-Policy with a fresh script nonce, refuses to be framed, and sends the other security headers; the web app sets them, so they hold on any host, and Nginx sends its own copy of the four it shares so none appears twice. Forms and BFF writes are refused with 403 unless the browser shows they came from this site. Design previews (`/`, `/foundations`, the overview state previews and "no matches") answer 404 unless `IHUB_SHOW_PREVIEWS=true`. Check: `curl -sI https://102-210-96-160.sslip.io/login | grep -i content-security-policy`.

## Everyday commands

Run from `/opt/ihub/stack` as `sudo -u ihub docker compose ...` (shown as `dc`):

| Task | Command |
|---|---|
| Everything at a glance | `sudo ihub-status` (live version, health, data release, private files, backup, timers, disk) |
| What is running, and healthy | `dc ps` |
| Which commit is live | `grep IHUB_TAG /opt/ihub/stack/.env` |
| Logs | `dc logs -f --tail 100 api web nginx` |
| Restart one service | `dc restart api` |
| Stop / start everything | `dc stop` · `dc up -d --wait` |
| Refresh the data now | `sudo systemctl start ihub-data.service` (log: `journalctl -u ihub-data`), or Actions → Pipeline → Run workflow |
| Back up now | `sudo systemctl start ihub-backup.service` |
| Timers | `systemctl list-timers 'ihub-*'` |
| Images on the server | `docker image ls` |
| Roll back | Actions → Deploy to VM → Run workflow with the older commit |

A damaged image is replaced by deploying again (Run workflow, same commit): the signed images are pulled again. The Images workflow rebuilds the images every Monday from the base images Dependabot keeps current (pinned by digest), and Deploy to VM then deploys them, so security patches arrive without a commit. The `postgres` and `nginx` images are pulled by `compose up`.

**After the first Images run (once):** an organisation owner makes the `ihub-api` and `ihub-web` packages public (repository → Packages → the package → Package settings → Change visibility), so the server can pull them without a stored credential. **On a server installed before ADR-034:** run `sudo ./install.sh` once to install cosign; until then each deploy builds on the server and says so in a warning.

## Backups and restore

The database is the only copy of accounts, saved charts and quarterly submissions. `ihub-backup.timer` writes `/var/backups/ihub/ihub-<time>.dump` every day (checked with `pg_restore --list` before it is kept) and deletes dumps older than `IHUB_BACKUP_DAYS` (14). Copy them off the server regularly as well.

To restore a dump (replaces the current data):

```bash
cd /opt/ihub/stack
sudo -u ihub docker compose stop api web
sudo cat /var/backups/ihub/ihub-<time>.dump |
  sudo -u ihub docker compose exec -T postgres sh -c 'pg_restore --clean --if-exists -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
sudo -u ihub docker compose start api web
```

`ihub.duckdb` and the `marts` schema need no backup: they come from the data releases.

## HTTPS and Google sign-in

HTTPS uses a free Let's Encrypt certificate ([ADR-029](decisions/ADR-029-https-on-the-vm.md)). The server needs a name. `<address with dashes>.sslip.io` (for example `102-210-96-160.sslip.io`) points at the address with no DNS to set up; a UNZA name works the same way. Ports 80 and 443 must be reachable from the internet. On the server:

```bash
sudo ihub-cert issue 102-210-96-160.sslip.io you@unza.zm
```

It does these things:
- checks that Nginx serves the challenge folder;
- gets the certificate (Let's Encrypt checks over port 80);
- switches Nginx to HTTPS: `http://` redirects, there is HSTS, and only TLS 1.2 and 1.3 are allowed;
- sets `IHUB_PUBLIC_URL=https://<name>` in `/etc/ihub/api.env` and restarts the API and web app;
- installs `ihub-cert.timer`, which renews twice a day when under 30 days are left and reloads Nginx.

Then add `https://<name>/auth/google/callback` to the OAuth client's redirect URIs in Google Cloud Console, so Google sign-in works.

The "Continue with Google" button shows on the login page only when the API has all three of these, in `/etc/ihub/api.env`:

| Setting | Set by |
|---|---|
| `IHUB_GOOGLE_CLIENT_ID` | you, from the OAuth client in Google Cloud Console |
| `IHUB_GOOGLE_CLIENT_SECRET` | you, from the same OAuth client |
| `IHUB_PUBLIC_URL` | `ihub-cert issue`, above (Google refuses plain `http://` redirect addresses other than localhost) |

Adding the redirect address in Google Cloud Console is not enough on its own. If the button is missing, the API's log says which setting is: `docker compose logs api | grep "Google sign-in is off"`.

- `sudo ihub-cert status` shows the name and the expiry date.
- `sudo ihub-cert renew` renews by hand.
- A server that had `install.sh` run before this change gets the command with:

  ```bash
  curl -fsSLo /tmp/ihub-cert https://raw.githubusercontent.com/DataLab-UNZA/ihub-data-analytics-platform/main/deploy/vm/ihub-cert
  sudo install -m 755 /tmp/ihub-cert /usr/local/sbin/ihub-cert
  ```

**If the certificate cannot be issued,** certbot's error says why, and nothing changes: the site stays on HTTP. The usual cause is that port 80 is not reachable from outside UNZA. Ask UNZA ICT to open ports 80 and 443 to the server, or see ADR-029's fallback. Until then, sign-in by emailed code works over HTTP; cookies are marked Secure only over HTTPS.

## Private files

The staff roster and the anonymised student extracts are personal data. They are allowed on this server only, under the Data Protection Act, 2021 ([ADR-009](decisions/ADR-009-user-store-and-staff-data.md), [ADR-022](decisions/ADR-022-student-records-dashboard.md)), and they live in **one place only**:

| File | On the server |
|---|---|
| staff roster | `/var/lib/ihub/private/staff_roster.csv` |
| student extracts | `/var/lib/ihub/private/students/*.xlsx` |
| Moodle activity logs | `/var/lib/ihub/private/learning/*.csv` ([ADR-036](decisions/ADR-036-learning-analytics-from-moodle-logs.md)) |

Nothing automatic touches this folder: deploys, rollbacks, the data refresh and the backup leave it exactly as it is, and CI proves it on every change (`tests/vm/stack_test.sh`, check 8). Never put these files under `/opt/ihub`: the deploy and the installer replace what is there.

To add or replace them, from your own computer:

```bash
ssh -p <ssh port> <admin user>@<server IP> 'mkdir -m 700 upload'
scp -P <ssh port> <the extracts>.xlsx <admin user>@<server IP>:upload/
ssh -p <ssh port> <admin user>@<server IP>
sudo install -o 10001 -g 10001 -m 600 ~/upload/*.xlsx /var/lib/ihub/private/students/
shred -u ~/upload/* && rmdir ~/upload                       # no copy left in your home folder
cd /opt/ihub/stack && sudo -u ihub docker compose restart api
```

Owner `10001` is the user the `api` container runs as: a file it cannot read makes the student dashboard show its sample charts, as if the data were missing. Never paste their contents into an issue, a chat or a workflow log.
