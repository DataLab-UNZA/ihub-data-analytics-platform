# ADR-032: Least privilege for data

- **Status:** Proposed
- **Date:** December 18, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Related:** [ADR-010](ADR-010-token-authentication-and-rbac.md) (roles and permissions), [ADR-024](ADR-024-containers-and-postgresql-on-the-vm.md) (the server), [ADR-028](ADR-028-security-baseline-and-threat-model.md) (rows 8, 9, 13 and 14), [ADR-031](ADR-031-two-step-sign-in.md) (second factor)

## Context

The API connected to PostgreSQL as the database owner. A flaw that let someone run SQL through the API (row 8 of ADR-028), or an insider with the API's settings (row 14), could therefore drop tables, rewrite the append-only reporting audit log, turn off its triggers or read the mart copy meant for DBeaver.

Every route checked a permission, but nothing proved that a new route would, or that one person could not reach another person's dashboards or quarterly records by changing an id in the address (rows 9 and 13). The reporting and workspace services also asked the role directly, so the second-factor rule of ADR-031 did not apply inside them.

The research queries were safe because they used parameters and allow-lists, but the linter's SQL-injection rule (`S608`) was switched off for the mart modules, so a future change could add an unsafe string without anyone noticing.

## Decision

1. **Two PostgreSQL logins.**
   - The **owner** (`POSTGRES_USER`) creates schemas and tables. Only one-shot jobs use it: `migrate` and `warehouse`. Its URL is in `/etc/ihub/owner.env`, which the API never reads.
   - The API uses **`ihub_app`** (`IHUB_APP_DB_ROLE`). It owns nothing. It has `CONNECT`, `USAGE` on the four store schemas (`auth`, `workspace`, `reporting`, `security`) and `SELECT`, `INSERT`, `UPDATE`, `DELETE` on their tables. It has no `UPDATE` or `DELETE` on the append-only tables (`auth.auth_events`, `reporting.audit_log`) and no access to `marts`. It is `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT`, with a connection limit and statement and idle-in-transaction timeouts of 60 seconds.
2. **A `migrate` job** (`python -m ihub.db.migrate`, Compose profile `jobs`) runs as the owner at every deploy before the API starts. It creates the schemas and tables, then creates or updates the app login and resets its grants, which also removes any grant added by hand. It runs again safely. If it fails, the deploy is rolled back like any failed start.
3. **The stores do not create tables when they cannot.** When the login has no `CREATE` on the database, a store only checks that its schema exists and otherwise stops with "run `python -m ihub.db.migrate` as the database owner first". Development and tests on SQLite, or as the owner, work as before.
4. **Installation.** `install.sh` writes `owner.env` with a generated password for the app login. It moves `api.env` to the app login only when `api.env` still uses the owner's URL, so a URL set by hand is kept. A server is moved over by running the installer again. Until then, `owner.env` is optional and the API keeps working as the owner.
5. **Every route declares its permission.** `require(...)` declares the permission as an OpenAPI security scope. A test reads the OpenAPI document and fails if a route has no scope, unless it is in a short public list or under `/api/auth/me`. It then calls every route with no token, with a bad token, with a role that lacks the scope, and as an administrator without the second factor.
6. **Object-level tests** check that one analyst cannot read, change or delete another person's dashboards, charts or quarterly records, and that oversight needs the second factor.
7. **The second factor is applied once, in the principal.** Without the second step, `AuthService.principal()` leaves out `SECOND_FACTOR_PERMISSIONS`, so every `has()` check in every service follows ADR-031. `role_grants()` still tells a route to answer `second_factor_required` instead of a plain 403.
8. **DuckDB is opened read-only and locked down** in the API and mart code: `read_only=True`, external access off, no extension loading or installing, and the configuration locked. Only the ingest code writes. A test parses the code and fails on any other `duckdb.connect`.
9. **SQL text is a `LiteralString`** (PEP 675). Mart queries are put together with `ihub.mart._sql.compose` from literal fragments, and `basedpyright` refuses a value from outside. Ruff `S608` now applies to `mart/` with no exceptions. Hypothesis tests feed hostile names and values to the Explore query builder and check that it either refuses them or produces SQL that treats them only as parameters.

## Consequences

- After the first deploy with this change, run `sudo ./install.sh` once more (or `--ref main`) on the server to move the API to `ihub_app`. The deploy log shows the migrate result on lines starting `migrate:`.
- Compose 2.24 or later is needed for the optional `owner.env` (`required: false`). The installer already installs a newer one.
- A new table in a store schema is granted to the app login at the next deploy, because `migrate` runs every time.
- A schema change made by hand as the owner is still possible. It is a deliberate step that needs the owner's password from `owner.env` or `postgres.env`.
- DBeaver users keep the `ihub_reader` login for the mart; the API cannot read the mart copy.
