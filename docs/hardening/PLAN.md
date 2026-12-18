# Hardening plan

The work that takes iHub from a working prototype to a production service: the gaps found in a review in December 2026, and the 20 attack types of [ADR-028](../decisions/ADR-028-security-baseline-and-threat-model.md). It is done one module at a time. Each module is one commit and one pull request from `dev/mainza` to `main`, and the next starts once it is merged. Anyone can pick up the next module from this page.

## Rules for every module

- **Gates:** ruff (lint and format), basedpyright, pytest on SQLite and PostgreSQL, coverage no lower than the floor and at least 90 % on changed lines, `pip-audit`, `npm audit`, gitleaks; plus the web and deploy checks when those parts change. The lint and type baselines may only shrink: a module that touches a file clears that file's entries.
- **Design:** routes stay thin (they call services); dependencies point at protocols (`typing.Protocol`) and are injected through `create_app`; each design pattern used is named in the module's docstring with the reason for it.
- **Standards:** type hints and docstrings on every public name, functions short enough to read at a glance, complexity at most 10, unit, integration and end-to-end tests including the failure paths.
- **Rating:** the pull request rates the module out of 10 on production quality, design, standards and the overall result, with the evidence. Anything below 10 is fixed before the pull request is opened.
- **Docs:** the module's rows in ADR-028 are updated, and so is this table.

## Modules

| # | Module | Answers (ADR-028 rows) | Status | Pull request |
|---|---|---|---|---|
| M0 | Quality and security gates in CI, threat model, this tracker | 15, 19 | Done | [DataLab-UNZA/ihub-data-analytics-platform#86](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/86), self-rated 10/10 |
| M1 | Edge and host hardening on the server: nginx limits and timeouts, container limits, firewall, fail2ban, security updates, SSH | 1, 6, 7, 12 | Done | [DataLab-UNZA/ihub-data-analytics-platform#95](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/95), self-rated 10/10 |
| M2 | HTTPS on the server (Let's Encrypt for `102-210-96-160.sslip.io`, or restricted access if that cannot work) | 2, 10, 11, 18 | Done | [DataLab-UNZA/ihub-data-analytics-platform#96](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/96), self-rated 10/10 |
| M3 | Rate limits, lockout and security events in the app | 1, 7, 12 | Done | [DataLab-UNZA/ihub-data-analytics-platform#100](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/100), self-rated 10/10 |
| M4 | Web: Content-Security-Policy, stricter CSRF checks, preview pages hidden | 9, 13, 16, 17 | Done | [DataLab-UNZA/ihub-data-analytics-platform#101](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/101), self-rated 10/10 |
| M5 | Second factor (TOTP) for sensitive roles, session list and revocation, safer emails | 3, 4, 5, 9, 11, 14 | Done | [DataLab-UNZA/ihub-data-analytics-platform#102](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/102), self-rated 10/10; [ADR-031](../decisions/ADR-031-two-step-sign-in.md) |
| M6 | Least privilege for data: app database login, route and object authorisation tests, query fuzzing | 8, 9, 13, 14 | Done | [DataLab-UNZA/ihub-data-analytics-platform#103](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/103), self-rated 10/10; [ADR-032](../decisions/ADR-032-least-privilege-for-data.md) |
| M7 | Upload safety: photos re-encoded, PDFs read in a sandbox | 20 | Done | [DataLab-UNZA/ihub-data-analytics-platform#104](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/104), self-rated 10/10; [ADR-033](../decisions/ADR-033-upload-safety.md) |
| M8 | Images built once in CI, scanned, signed and pulled by the server; `ihub-ship` in the repository | 6, 15, 20 | In review | [DataLab-UNZA/ihub-data-analytics-platform#105](https://github.com/DataLab-UNZA/ihub-data-analytics-platform/pull/105), self-rated 10/10; [ADR-034](../decisions/ADR-034-images-built-in-ci-signed-and-pulled.md); `deploy/vm/deploy.sh` is the ship script (pull, with `build` as the fallback); the Artifact Registry push moves to M9 |
| M9 | Cloud Run back as an HTTPS standby, redeployed with every release; images also pushed to Artifact Registry | 1, 2, 14, 18 | Next | |
| M10 | Backups: restore drill, encrypted immutable off-site copies | 6 | | |
| M11 | Request IDs, security event page, uptime alerts, incident response guide | 14 | | |
| M12 | Browser tests (Playwright) in CI | 9, 13, 16, 17 | | |
| M13 | Data gaps: examination papers left out, source credentials reported | | | |
| M14 | Final scan (OWASP ZAP, Trivy, TLS) and rating | all | | |

## Hotfixes between modules

- **Deploy time limit (December 2026):** the "Deploy to VM" job may now run for GitHub's maximum of 6 hours instead of 45 minutes, because building the images on the server's slow disk can take longer than 45 minutes. M8 keeps it: until the image packages are public and the server has cosign, deploys still build on the server.

## If the work stops part-way

Every merged module leaves `main` working. To continue: bring `dev/mainza` level with `main`, then start the module marked **Next**. If a student's Claude usage runs out, push `dev/mainza` and email Lighton Phiri with the subject "iHub: please run on Max", the branch and the module.
