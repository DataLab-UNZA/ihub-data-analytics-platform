# ADR-028: Security baseline and threat model

- **Status:** Proposed
- **Date:** December 17, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Related:** [ADR-010](ADR-010-token-authentication-and-rbac.md) (sign-in, tokens, roles), [ADR-022](ADR-022-student-records-dashboard.md) (student extracts), [ADR-024](ADR-024-containers-and-postgresql-on-the-vm.md) (the VM stack)

## Context

iHub now holds personal data (staff accounts, quarterly returns and anonymised student extracts) and is reachable from the internet. Its defences were added feature by feature and never checked against a list of attacks. This ADR fixes that list, says which control answers each attack and in which hardening module it is built ([`docs/hardening/PLAN.md`](../hardening/PLAN.md)), and says plainly which attacks the app cannot stop on its own.

## Decision

1. **Every change is checked by CI gates** that cannot be skipped: ruff with security (`S`, bandit), complexity (`C90`, at most 10), docstring (`D`), type-hint (`ANN`) and pylint (`PL`) rules; basedpyright; coverage that may not fall; `pip-audit`, `npm audit --audit-level=high` and gitleaks; GitHub Actions pinned to commit hashes; Dependabot weekly. Code that predates the gates is listed in a baseline that may only shrink.
2. **The threat model below is the security requirement.** A hardening module is finished when its rows are built, tested and marked done here.
3. **Defence in depth**: each attack is met at more than one layer (network edge, app, data) where the layer exists, so that one mistake is not a breach.

## Threat model

Status: **Done** (built and tested), **Planned** (module named), **Outside the app** (owner named).

| # | Attack | Already in place | Controls to add (module) | Status |
|---|---|---|---|---|
| 1 | DoS / DDoS | Sign-in rate limit in nginx; email-code limits per address | nginx request and connection limits, slow-client timeouts; container CPU, memory and process limits; uvicorn concurrency limit (M1). Rate limits in the app, for Cloud Run too, per client address and per session ([ADR-030](ADR-030-rate-limits-and-lockout-in-the-app.md), M3). Volumetric floods beyond the VM's link need an upstream filter: Cloud Run standby (M9); a scrubbing service is a decision for UNZA ICT | Edge and host limits: Done (M1); app limits: Done (M3); Planned (M9); volumetric: Outside the app (UNZA ICT) |
| 2 | Man in the middle | Cookies are httpOnly and SameSite | HTTPS with HSTS on the VM (M2, ADR-029); Cloud Run is HTTPS only (M9); outgoing calls verify certificates (connectors, `tls.py`) | VM: Done (M2); Planned (M9) |
| 3 | Phishing | Sign-in needs no password; email codes expire in 10 minutes | Emails carry no link except the site's own address and say iHub never asks for a code; new sign-in notices (M5) | Done (M5, [ADR-031](ADR-031-two-step-sign-in.md)); staff awareness: Outside the app (UNZA ICT) |
| 4 | Whale phishing | Roles limit what each account sees | A second factor (TOTP) for administrators, executives and unit heads (M5); admins told of every role change (M5) | Done (M5) |
| 5 | Spear phishing | As 3 | As 3 and 4; email sender authentication (SPF, DKIM, DMARC) of the sending domain | Done (M5); DMARC: Outside the app (domain owner) |
| 6 | Ransomware | Read-only containers, no capabilities | Restore drill; encrypted, immutable off-site backup copies (M10); security updates (M1); signed images verified before deploy, base images pinned by digest and rebuilt weekly (M8, [ADR-034](ADR-034-images-built-in-ci-signed-and-pulled.md)) | Security updates: Done (M1); signed images: Done (M8); Planned (M10) |
| 7 | Password attacks | No passwords: Google or one-time email codes | Account lockout after 10 wrong codes in 24 hours, with an email to the address and an audit entry (ADR-030, M3); SSH by key only (M1: `ihub-harden --ssh-keys-only`, once the admin signs in with a key) | SSH: Done (M1); lockout: Done (M3) |
| 8 | SQL injection | Parameters everywhere; Explore names come from an allow-list | Least-privilege database login `ihub_app` that owns nothing (M6); DuckDB opened read-only with external access off (M6); SQL typed as `LiteralString` and ruff `S608` enforced in `mart/` (M6); fuzz tests of the query builder (M6) | Done (M6, [ADR-032](ADR-032-least-privilege-for-data.md)) |
| 9 | URL interpretation | Every API route checks a permission (ADR-010) | A test that fails if any route lacks a permission check; object-level checks (M6); preview pages hidden in production unless `IHUB_SHOW_PREVIEWS=true` (M4); second factor for admin pages (M5) | Done (M4, M5, M6) |
| 10 | DNS spoofing | Outgoing calls verify certificates | HSTS so browsers refuse a spoofed plain-HTTP site (M2); DNSSEC is the domain owner's | HSTS: Done (M2); DNSSEC: Outside the app (sslip.io, then UNZA ICT) |
| 11 | Session hijacking | Refresh tokens rotate and a reused one revokes the whole session (ADR-010) | Secure cookies over HTTPS (M2; `__Host-` not needed, see ADR-029); list and revoke sessions; sessions revoked on role change (M5) | Secure cookies: Done (M2); sessions: Done (M5) |
| 12 | Brute force | Five wrong tries per code, five codes an hour per address | Per-address and global limits and lockout in the app (ADR-030, M3); fail2ban on SSH and nginx (M1) | Done (M1, M3) |
| 13 | Web attacks (CSRF, parameter tampering) | Origin check on writes; SameSite cookies | Writes need a same-host Origin or Referer, and `Sec-Fetch-Site: same-origin` when the browser sends it; a test fails if any writing route skips the check (M4); object-level authorisation tests (M6) | Done (M4, M6) |
| 14 | Insider threats | Roles; audit log of sign-ins; reporting audit log is append-only | Second factor for sensitive permissions; alerts on role changes (M5); app database login without ownership (M6); admin emails out of the workflows (M9) | Second factor and alerts: Done (M5); app login: Done (M6); Planned (M9) |
| 15 | Trojan horses | Locked dependencies | Images built once in CI, signed keyless with cosign and verified by the server before it pulls them by digest; SBOM attached; Trivy stops any fixable CRITICAL vulnerability (M8, [ADR-034](ADR-034-images-built-in-ci-signed-and-pulled.md)); base images pinned by digest; dependency audit in CI (M0) | Done (M0, M8) |
| 16 | Drive-by attacks | No third-party scripts | Content-Security-Policy with a fresh nonce per page and `'strict-dynamic'`, framing refused, `Cross-Origin-Opener-Policy` and `-Resource-Policy`, set by the web app so every host sends them (`web/src/lib/security-headers.js`, M4) | Done (M4) |
| 17 | Cross-site scripting | React escapes output; no raw HTML rendering | CSP (M4); lint rules forbidding raw HTML and eval (`react/no-danger`, `eslint-plugin-no-unsanitized`, `eslint-plugin-security`), with no warnings allowed (M4) | Done (M4) |
| 18 | Eavesdropping | PostgreSQL only on localhost and SSH tunnels | HTTPS (M2, M9) | VM: Done (M2); Planned (M9) |
| 19 | Birthday attacks | SHA-256 and HMAC-SHA256 throughout; 256-bit keys | ruff `S324` forbids MD5 and SHA-1 (M0) | Done (M0) |
| 20 | Malware | Uploads checked by type and size | Photos drawn again as WebP with metadata and appended data left behind and a 50-megapixel cap; PDFs read in a separate process with memory, CPU and time limits and no secrets (M7, [ADR-033](ADR-033-upload-safety.md)); image scanning with Trivy before publishing (M8) | Done (M7, M8) |

## Consequences

- CI is stricter: a pull request that adds a lint baseline entry, lowers coverage or adds a vulnerable package fails.
- Some attacks cannot be stopped by an application: staff awareness of phishing, antivirus and firewalls on staff computers, DNSSEC, email domain authentication and protection from floods larger than the server's link. They are listed with their owner, so they are not forgotten.
- Each later ADR that changes a control updates its row here.
