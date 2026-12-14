# ADR-023: Hosting on a virtual machine

- **Status:** Proposed; decisions 1 to 4, 6 and 7 superseded by [ADR-024](ADR-024-containers-and-postgresql-on-the-vm.md), decision 8 by [ADR-025](ADR-025-retire-cloud-run.md)
- **Date:** December 12, 2026
- **Decided by:** (author to add), for review by Lighton Phiri

## Context

The app runs on Google Cloud Run ([ADR-002](ADR-002-hosting.md)): a web container and an API sidecar, rebuilt for every deploy, with a temporary disk. That disk is why accounts live in a SQLite file that is erased when an instance is replaced ([ADR-018](ADR-018-local-account-store.md)), why quarterly reporting refuses to start there ([ADR-019](ADR-019-quarterly-research-reporting.md)) and why private files (the staff roster, student extracts) cannot be used in production.

The team now has an Ubuntu virtual machine with a public address and only SSH, HTTP and HTTPS open, and wants the system hosted there. A permanent disk removes the three limits above, and the server can later host PostgreSQL.

## Decision

1. **Native services, not containers.** The API runs under systemd as `ihub-api` (uvicorn on `127.0.0.1:8000`) and the web app as `ihub-web` (the Next.js standalone server on `127.0.0.1:3000`), both as the unprivileged `ihub` user, in a systemd sandbox (read-only system, no privileges, writable data folder only). Nginx is the only public process (ports 80 and 443). The API is reachable from the server only, as on Cloud Run. Containers would add a registry and an image build to a single server that can build the code itself; the Dockerfiles stay for Cloud Run.
2. **Releases.** Each commit is built in its own folder, `/opt/ihub/releases/<commit>`, from a bare clone, while the live release keeps serving. `/opt/ihub/current` points at the live release and is switched in one step once a build is complete. Both services restart and `/healthz` must answer within two minutes; otherwise the previous release is switched back automatically. A release built before is reused, so a rollback takes seconds. The three newest releases are kept.
3. **Data and settings live outside releases.** `/var/lib/ihub` holds the research mart, the auth, workspace and reporting SQLite files, and `private/` (mode 700) for files only the service may read. `/etc/ihub/api.env` and `web.env` (root-owned, readable by the `ihub` group) hold the settings. The sign-in secret is generated on the server by the installer; other secrets are typed in on the server. None are stored in GitHub, and the web app gets none.
4. **One installer, one deploy script.** `deploy/vm/install.sh` prepares a server once and is safe to run again: pinned Node.js (24 LTS) and uv versions, swap on small servers, automatic security updates, the firewall (SSH rate-limited, 80, 443), the services and the first deploy. `deploy/vm/deploy.sh <commit>` deploys or rolls back. Deploys and data refreshes take a lock, so they never overlap.
5. **GitHub deploys over SSH with a key that can do nothing else.** Every push to `main` is deployed once CI has passed on it (or by hand, to any commit). The `Deploy to VM` workflow signs in as `ihub` with a deploy key whose `authorized_keys` entry forces `ssh-deploy.sh` and sets `restrict`: the client can only name the commit to deploy. The server's host key is pinned. The workflow runs under a `production-vm` environment that can require approval, and skips itself until `VM_HOST` is set. No password is stored anywhere. The `ihub` user may restart its two services with sudo and nothing more.
6. **Data refresh with checks.** Every Monday at 05:00 UTC, three hours after the pipeline publishes `data-YYYY-MM-DD`, `ihub-data.timer` downloads the newest release (resuming after interruptions). It goes live only when its SHA-256 matches the digest GitHub publishes and the app can read publications from it; the old file is kept and restored if the API is not healthy afterwards.
7. **Backups.** `ihub-backup.timer` copies the SQLite stores nightly with SQLite's online backup, checks each copy and keeps 14 days in `/var/backups/ihub`. The research mart needs no backup.
8. **The VM is the only automatic deploy.** The Cloud Run workflow runs only by hand, and the weekly pipeline redeploys Cloud Run only while the repository variable `CLOUD_RUN_ENABLED` is `true`, so the old service can be kept for a while and then deleted in a later, separate change.

## Consequences

- Accounts, saved charts and quarterly reporting survive restarts. `IHUB_ALLOW_EPHEMERAL_AUTH=true` is still needed, because the code checks it; its name now describes Cloud Run only.
- The server is the only copy of accounts and submissions: `/var/backups/ihub` must also be copied off the server, which is not automated yet.
- Builds run on the server and take several minutes; the live release keeps serving meanwhile, and a restart costs a few seconds.
- Private files can be placed in `/var/lib/ihub/private/`, but the Data Protection Act, 2021 question in [ADR-009](ADR-009-user-store-and-staff-data.md) and [ADR-022](ADR-022-student-records-dashboard.md) must be settled before the staff roster or student extracts are copied to a shared server.
- Google sign-in needs HTTPS, so it needs a domain name and a certificate (`certbot --nginx`). Until then sign-in by emailed code works over HTTP, and sign-in cookies are not marked Secure (the web app marks them Secure only behind HTTPS), so the server must move to HTTPS before real use.
- Operating-system upgrades beyond security updates, disk space and monitoring are now the team's job, not Google's.
- PostgreSQL can run on the same server when the stores move to it (ADR-019); that is not part of this decision.

## Alternatives considered

- **Docker Compose with the existing images.** Closer to Cloud Run, but needs Docker and a registry (or a slow image build on each deploy) on the server; worth revisiting if more services are added.
- **Building in place (`git pull` and restart).** Simpler, but the site breaks while it builds and a failed build leaves it broken; releases avoid both.
- **Keep Cloud Run.** Rejected by the team for the reasons in Context.
