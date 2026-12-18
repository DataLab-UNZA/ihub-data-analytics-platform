# ADR-024: Containers and PostgreSQL on the virtual machine

- **Status:** Proposed
- **Date:** December 13, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Supersedes:** decisions 1 to 4, 6 and 7 of [ADR-023](ADR-023-hosting-on-a-virtual-machine.md); its decisions 5 and 8 (SSH deploys after CI, Cloud Run by hand only) stay; decision 8 was later superseded by [ADR-025](ADR-025-retire-cloud-run.md)

## Context

ADR-023 runs iHub natively on the VM: a Git clone and every built release stay on the server, and the app's own data is in SQLite files. The team wants three changes:

- **No source code on the server.** Only images and running containers should be there, so a break-in, a careless `scp` or a backup of the disk does not carry the code, and what runs is exactly what was built.
- **Containers.** Each part can be stopped, restarted, inspected or replaced on its own, and a damaged or patched image is rebuilt the same way every time.
- **PostgreSQL as the standard database,** browsable with a tool such as DBeaver, holding the app's data and the research analytics. ADR-009 and ADR-019 already expected PostgreSQL once the disk was permanent.

## Decision

1. **Docker Compose stack.** `deploy/vm/compose.yaml` runs `nginx` (the only public container, port 80), `web` (Next.js), `api` (FastAPI) and `postgres` (17, data in a named volume). Two jobs share the images but never stay running: `warehouse` (data refresh) and `backup`. The app containers run as non-root users with read-only file systems, all capabilities dropped, `no-new-privileges`, health checks and rotated logs. The API is reachable inside the stack only.
2. **Images are built on the server, then the source is deleted.** *(Superseded by [ADR-034](ADR-034-images-built-in-ci-signed-and-pulled.md): the images are built, scanned and signed in CI and the server pulls them after checking the signature; building here is the fallback.)* GitHub streams `git archive <commit>` over SSH to `ihub-deploy`, the only command its key may run. The source is unpacked into a private temporary folder, the images `ihub-api:<commit>` and `ihub-web:<commit>` are built with iHub's own BuildKit builder, and the folder is deleted whatever the outcome. After a healthy start, every other iHub image and the builder's cache (which holds source layers) are deleted. No registry is needed, and no credential to one.
3. **Health-gated switch with automatic rollback.** The new configuration replaces the live one only for `docker compose up --wait`; if any container is not healthy in time (300 s), the previous configuration and images are started again and the deploy fails. A rollback to an older commit is a deploy of that commit.
4. **PostgreSQL for the app's own data, one schema per store.** `auth`, `workspace` and `reporting` each get a schema; the stores (`ihub.*.postgres_store`) implement the same protocols as the SQLite ones, and `ihub.storage` picks PostgreSQL when `IHUB_DATABASE_URL` is set (Strategy and Factory: the services depend on the protocol only). Connections come from one pool per process. Schemas are created on first use under an advisory lock. The reporting audit log is append-only in the database itself (triggers refuse `UPDATE`, `DELETE` and `TRUNCATE`). SQLite stays for development and tests; the test suites run on both.
5. **The research mart is copied into PostgreSQL; the API keeps DuckDB.** `ihub.warehouse` downloads the newest data release (resumable), checks its SHA-256 against GitHub's digest and that the app can read it, swaps it in (keeping the previous file), then copies the `marts` and `meta` schemas into PostgreSQL with `COPY`, built in a staging schema and swapped in one transaction. The API's queries are unchanged: rewriting them for PostgreSQL would be a larger, separate change with no benefit to users yet.
6. **Database access through SSH only.** PostgreSQL is published on the server's `127.0.0.1` only; DBeaver connects through an SSH tunnel with the read-only `ihub_reader` login (`pg_read_all_data`, read-only transactions). The owner password and the reader password are generated on the server and kept in `/etc/ihub/postgres.env`.
7. **Backups are database dumps.** A daily `pg_dump` (custom format), checked with `pg_restore --list` before it is kept, 14 days kept.
8. **One installer.** `install.sh` installs Docker from Docker's signed repository, the deploy command, the timers and the firewall, writes the settings without overwriting them, moves a native ADR-023 install to containers (removing its code, builds and tools), and deploys.

## Consequences

- The server holds no source code between deploys. During a deploy (about ten minutes, mostly the web build) the source exists in a private temporary folder.
- Each deploy builds from scratch, because the build cache is deleted; it is slower than reusing layers, and base images are pulled fresh, so security patches arrive with each deploy.
- The `ihub` user can use Docker, which is as strong as root. It has no password and is reached only through the forced deploy command and the timers; anyone who can deploy to `main` can already run code on the server.
- Docker publishes ports past `ufw`; the stack publishes only port 80 publicly and PostgreSQL on localhost.
- Accounts from the native install are not migrated: they are kept in `/var/lib/ihub/native` and people sign in again. There were only test accounts.
- The marts in PostgreSQL are a copy, refreshed weekly; changing them there has no effect on the app (the reader login cannot change them anyway).
- HTTPS needs a certificate mounted into the `nginx` container: a follow-up change, as Google sign-in waits for it.

## Alternatives considered

- **Build images in GitHub Actions and push to a registry (GHCR).** Faster deploys and no build tools on the server, but it adds a registry and its credentials, and the team asked for the images to be built on the server.
- **Clone the repository on the server.** A clone needs Git credentials or a public repository on the server and leaves `.git` history behind; streaming one commit's archive needs neither.
- **The DuckDB `postgres` extension for the mart copy.** Fewer lines, but it downloads an extension at run time and gives less control over types and the atomic swap.
- **Moving the API's queries to PostgreSQL.** The end state for a governed warehouse, but out of scope here.
