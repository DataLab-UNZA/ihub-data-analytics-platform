# Deploying to the virtual machine

How iHub is hosted on an Ubuntu virtual machine instead of Google Cloud Run. The reasons and the design are in [ADR-023](decisions/ADR-023-hosting-on-a-virtual-machine.md). Merges to `main` deploy to the VM only, once CI has passed; Cloud Run ([DEPLOYMENT.md](DEPLOYMENT.md)) is deployed only by hand until the team retires it.

```
browser ──► Nginx :80/:443 ──► ihub-web (Next.js, 127.0.0.1:3000) ──► ihub-api (FastAPI, 127.0.0.1:8000)
                                                                          └── /var/lib/ihub (mart, accounts, reporting)
merge to main ──► CI passes ──► Deploy to VM (GitHub) ──ssh──► deploy.sh: build beside the live release ──► switch ──► health check
Monday 02:00 UTC  Pipeline publishes data-YYYY-MM-DD ──► Monday 05:00 UTC  ihub-data.timer checks and swaps it in
Every night 01:30 UTC  ihub-backup.timer copies accounts, saved charts and reporting
```

| Path on the server | What it holds |
|---|---|
| `/opt/ihub/current` | link to the live release |
| `/opt/ihub/releases/<commit>` | one built release per commit (the three newest are kept) |
| `/opt/ihub/repo.git` | bare clone that deploys fetch from |
| `/var/lib/ihub` | `ihub.duckdb` and the `auth`, `workspace` and `reporting` SQLite files; `private/` for private files |
| `/var/backups/ihub` | nightly backups (14 days) |
| `/etc/ihub/api.env`, `web.env` | settings (root-owned, readable by the `ihub` group only) |

Requirements: Ubuntu 22.04 or 24.04, 2 vCPUs, 4 GB of memory (the installer adds swap below that, since the web build needs about 2 GB), 20 GB of disk.

## 1. Sign in to the server with a key

Never share a server password in a chat, an issue or a commit; if one was shared, change it with `passwd`. From your own computer:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/ihub_vm                     # set a passphrase
ssh-copy-id -i ~/.ssh/ihub_vm.pub -p <ssh port> <admin user>@<server IP>
ssh-add ~/.ssh/ihub_vm                                      # type the passphrase once per session
ssh -p <ssh port> <admin user>@<server IP>
```

## 2. Install (once; safe to repeat)

Make a key that GitHub will use to deploy (on your computer; no passphrase, it will live in a GitHub secret):

```bash
ssh-keygen -t ed25519 -N "" -C github-deploy -f ihub_deploy
```

On the server:

```bash
curl -fsSLO https://raw.githubusercontent.com/DataLab-UNZA/ihub-data-analytics-platform/main/deploy/vm/install.sh
sudo bash install.sh \
  --public-url http://<server IP> \
  --admins "you@unza.zm,colleague@unza.zm" \
  --deploy-key "ssh-ed25519 AAAA... github-deploy"   # the one line in ihub_deploy.pub
```

`--deploy-key` can be left out and given in a later run.

It installs Git, Node.js 24, uv 0.13.7 (with Python 3.12), Nginx and the tools the scripts use; adds swap if needed; turns on automatic security updates; creates the `ihub` user and the folders above; writes `/etc/ihub/*.env` (generating the sign-in secret on the server); installs the services, timers and Nginx site; opens the firewall for the SSH port sshd really uses (rate-limited) plus 80 and 443; and runs the first deploy, which also downloads the newest data release (about 120 MB, resumed if interrupted). `--ref <commit or branch>` deploys something other than `main`.

## 3. Settings

```bash
sudo nano /etc/ihub/api.env
sudo systemctl restart ihub-api.service ihub-web.service
```

Fill in the SMTP settings (the mailbox that sends sign-in codes). Keep `IHUB_REQUIRE_SIGN_IN` and `IHUB_REPORTING_ENABLED` the same in `api.env` and `web.env`. Then open `http://<server IP>/` and sign in with an emailed code; the addresses given to `--admins` become admins on first sign-in.

## 4. HTTPS and Google sign-in (needs a domain)

Sign-in cookies are marked Secure only over HTTPS, so move to HTTPS before real use.

1. Point a DNS `A` record at the server's public IP.
2. In `/etc/nginx/sites-available/ihub.conf`, replace `server_name _;` with the name; `sudo nginx -t && sudo systemctl reload nginx`.
3. `sudo apt-get install -y certbot python3-certbot-nginx && sudo certbot --nginx --redirect --hsts -d <domain>`
4. In `api.env`, set `IHUB_PUBLIC_URL=https://<domain>` and the Google client ID and secret; restart both services.
5. In the Google console, add `https://<domain>/auth/google/callback` as an authorised redirect URI.

## 5. Deploys from GitHub

`Deploy to VM` (`.github/workflows/deploy-vm.yml`) deploys every merge to `main` as soon as CI has passed on it (a red CI deploys nothing), or any commit by hand (Actions → Deploy to VM → Run workflow; an older commit rolls back). It skips itself until `VM_HOST` is set. In GitHub → repository → **Settings → Secrets and variables → Actions**:

- variables: `VM_HOST` = the server IP (or domain), `VM_SSH_PORT` = the SSH port, optionally `VM_PUBLIC_URL`;
- secrets: `VM_SSH_KEY` = the contents of `ihub_deploy` (the private key), `VM_SSH_KNOWN_HOSTS` = the output of `ssh-keyscan -p <ssh port> <server IP>`.

Then create the `production-vm` environment (**Settings → Environments**) with required reviewers, as for Cloud Run, and delete `ihub_deploy` from your computer. The deploy key can only start a deploy: its `authorized_keys` entry forces `deploy/vm/ssh-deploy.sh` and allows no shell, forwarding or terminal.

## How a deploy works

`deploy.sh <commit>` (run by GitHub, or by hand as `ihub`):

1. fetches the repository and resolves the commit;
2. builds it in `/opt/ihub/releases/<commit>` with the locked packages (`uv sync --frozen`, `npm ci`, `next build`), while the live release keeps serving; a release built before is reused;
3. switches `/opt/ihub/current` to it in one step and restarts both services;
4. waits up to two minutes for `/healthz`; if it does not answer, switches back to the previous release and fails;
5. removes releases beyond the three newest (never the live one or the one before it).

## Everyday commands

| Task | Command |
|---|---|
| Deploy the newest `main` | `sudo -u ihub /opt/ihub/current/deploy/vm/deploy.sh` |
| Roll back to a commit | `sudo -u ihub /opt/ihub/current/deploy/vm/deploy.sh <commit>` |
| Which commit is live | `cat /opt/ihub/current/REVISION` |
| Refresh the data now | `sudo systemctl start ihub-data.service` |
| Back up now | `sudo systemctl start ihub-backup.service` |
| Status | `systemctl status ihub-api ihub-web` · `systemctl list-timers 'ihub-*'` |
| Logs | `sudo journalctl -u ihub-api -u ihub-web -f` |
| Health | `curl -s http://127.0.0.1:3000/healthz` |

## Backups and restore

The server is the only copy of accounts, saved charts and quarterly submissions. `ihub-backup.timer` copies them every night to `/var/backups/ihub/<time>/` and keeps 14 days (`IHUB_BACKUP_DAYS`). Also copy that folder off the server regularly, for example `rsync -a -e "ssh -p <port>" <admin>@<server>:/var/backups/ihub/ ./ihub-backups/` (an administrator needs read access to it).

To restore one store:

```bash
sudo systemctl stop ihub-api.service
sudo -u ihub cp /var/backups/ihub/<time>/auth.sqlite /var/lib/ihub/auth.sqlite
sudo systemctl start ihub-api.service
```

`ihub.duckdb` needs no backup: it is downloaded again from the data releases, and the previous one is kept as `ihub.duckdb.previous`.

## Private files

The staff roster (`/var/lib/ihub/private/staff_roster.csv`) and student extracts (`/var/lib/ihub/private/students/*.xlsx`) work on this server, but copy them only after UNZA confirms their use under the Data Protection Act, 2021 ([ADR-009](decisions/ADR-009-user-store-and-staff-data.md), [ADR-022](decisions/ADR-022-student-records-dashboard.md)): `scp` to your home folder, then `sudo install -o ihub -g ihub -m 600 <file> /var/lib/ihub/private/...` and restart the API.
