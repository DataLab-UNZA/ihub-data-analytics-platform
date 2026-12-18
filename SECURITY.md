# Security policy

iHub holds personal data: staff accounts, quarterly returns and anonymised student extracts. This page says how to report a weakness and how the team handles secrets. The threat model and the controls for each kind of attack are in [ADR-028](docs/decisions/ADR-028-security-baseline-and-threat-model.md); the hardening work is tracked in [`docs/hardening/PLAN.md`](docs/hardening/PLAN.md).

## Reporting a vulnerability

Do **not** open a public issue. Email Lighton Phiri (lighton.phiri@unza.ac.zm) with the subject "iHub security", what you found, how to reproduce it and what it exposes. You will get an answer within five working days. Please give the team a chance to fix it before telling anyone else.

## Supported versions

Only the newest commit of `main` is supported. It is what runs on the server and on the Cloud Run standby.

## Secrets

- No secret is ever committed (CLAUDE.md). CI scans every commit with gitleaks and fails if one is found.
- Secrets live in `/etc/ihub/*.env` on the server (root only, mode 600) and in GitHub environment secrets for workflows. They are never pasted into chats, issues, pull requests or logs.
- **A secret that has been shown anywhere else is rotated at once**, even if nobody seems to have used it:

| Secret | Where to rotate it | Then update |
|---|---|---|
| Google sign-in client secret (`IHUB_GOOGLE_CLIENT_SECRET`) | Google Cloud Console → APIs & Services → Credentials → the OAuth client → Reset secret | `/etc/ihub/api.env` on the server, the `production` environment secret |
| Gmail app password (`IHUB_SMTP_PASSWORD`) | Google Account → Security → App passwords: delete the old one, create a new one | `/etc/ihub/api.env`, the `production` environment secret |
| Token signing secret (`IHUB_AUTH_SECRET`) | `openssl rand -base64 48` | `/etc/ihub/api.env`; everyone signs in again |
| PostgreSQL passwords | `ALTER ROLE ... PASSWORD` as the owner; for `ihub_app`, change `IHUB_APP_DB_PASSWORD` and the URL in `api.env` together and deploy (the `migrate` job sets it) | `/etc/ihub/postgres.env`, `owner.env` and `api.env` |
| Deploy SSH key (`VM_SSH_KEY`) | New key pair; `install.sh --deploy-key` with the new public half | The repository secret |

After changing a value on the server, restart the containers that read it: `sudo docker compose --project-directory /opt/ihub/stack --project-name ihub up --detach --force-recreate api web`.

## Dependencies

Dependabot proposes updates every week. CI refuses a pull request if `pip-audit` or `npm audit` reports a known vulnerability of high or critical severity.
