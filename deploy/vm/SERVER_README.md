# The iHub server

This server runs the iHub Data Analytics Platform in Docker containers. Everything about it is in
`docs/DEPLOYMENT.md` on GitHub: https://github.com/DataLab-UNZA/ihub-data-analytics-platform

**See what is happening:** `sudo ihub-status` (live version, container health, data, private
files, backups, timers, disk).

## Where everything is

| Folder or file | What it holds | Who changes it |
|---|---|---|
| `/opt/ihub/README.md` | this map | `install.sh` |
| `/opt/ihub/stack` | the live `compose.yaml`, Nginx and PostgreSQL configuration, and `.env` naming the live commit | each deploy |
| `/etc/ihub/api.env`, `web.env`, `postgres.env`, `owner.env` | settings and secrets (SMTP, sign-in secret, database passwords); the API logs in as `ihub_app`, and only the `migrate` and `warehouse` jobs read the owner's URL in `owner.env` | a person, with `sudo nano` |
| `/var/lib/ihub/data` | the research data file `ihub.duckdb` (and `.previous`, `.release`) | the data refresh |
| `/var/lib/ihub/private` | personal data: `staff_roster.csv`, `students/*.xlsx` and `learning/*.csv` (owner 10001, mode 600) | a person only; nothing automatic touches it |
| `/var/backups/ihub` | daily database dumps, 14 days kept | the backup timer |
| Docker volume `ihub_pgdata` | PostgreSQL's data (accounts, saved dashboards, reporting, research marts) | the app |
| `/usr/local/sbin/ihub-deploy` | the only command GitHub's key may run: deploy a commit, or `refresh-data` | `install.sh` |
| `/usr/local/bin/ihub-status` | the status screen | `install.sh` |
| `/usr/local/sbin/ihub-cert` | HTTPS: `issue <name> <email>` once, then `ihub-cert.timer` renews by itself; `status` shows the expiry | `install.sh` |
| `/var/lib/ihub/letsencrypt` | the HTTPS certificate and its key (root only) | certbot, through `ihub-cert` |
| `/usr/local/sbin/ihub-harden` | the server's hardening: firewall, fail2ban, kernel and SSH settings, security updates (safe to run again) | `install.sh` |
| `/var/log/ihub/edge/error.log` | requests Nginx refused, read by fail2ban (7 days kept) | Nginx |
| `/etc/ihub/trusted-cidrs` | address ranges fail2ban never bans, one per line (optional) | a person |

No source code is kept here: each deploy unpacks one commit's configuration into a temporary
folder, checks the signatures of the images GitHub built for it (`cosign`, in /usr/local/bin),
pulls them, and deletes the folder. Only a deploy run with `build` builds the images here.

## What runs by itself

| When | What |
|---|---|
| every merge to `main`, once the checks pass | GitHub sends the new version here; it is built, started, and undone if it is not healthy |
| after the weekly Pipeline workflow on GitHub | GitHub asks this server to install the new data release |
| daily 01:30 UTC | `ihub-backup.timer`: database backup |
| daily 05:00 UTC | `ihub-data.timer`: data refresh, in case GitHub's request failed |

## Everyday commands

Run from `/opt/ihub/stack`; `dc` means `sudo -u ihub docker compose`.

| Task | Command |
|---|---|
| Status | `sudo ihub-status` |
| Logs | `dc logs -f --tail 100 api web nginx` |
| Restart the API (after adding private files) | `dc restart api` |
| Refresh the data now | `sudo systemctl start ihub-data.service` |
| Back up now | `sudo systemctl start ihub-backup.service` |
| Who is banned | `sudo fail2ban-client status sshd` and `sudo fail2ban-client status ihub-edge` |
| Lift a ban | `sudo fail2ban-client set ihub-edge unbanip <address>` (or `sshd`) |
| Roll back | on GitHub: Actions → Deploy to VM → Run workflow, with an older commit |
