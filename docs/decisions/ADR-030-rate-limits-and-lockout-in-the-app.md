# ADR-030: Rate limits and sign-in lockout inside the app

- **Status:** Proposed
- **Date:** December 17, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Related:** [ADR-010](ADR-010-token-authentication-and-rbac.md) (sign-in), [ADR-024](ADR-024-containers-and-postgresql-on-the-vm.md) (PostgreSQL on the VM), [ADR-028](ADR-028-security-baseline-and-threat-model.md) (rows 1, 7 and 12)

## Context

Nginx limits requests on the VM (M1), but:
- Cloud Run, the planned standby (M9), has no Nginx;
- Nginx cannot tell who is signed in, and many people at UNZA reach the internet through one shared address, so an edge limit per address treats them as one client;
- a code guesser can spread wrong codes over many fresh codes, and the per-code limit (5 wrong tries) and per-address limit (5 codes an hour) still allowed about 120 wrong codes a day for one address.

## Decision

1. **The API keeps its own limits** (`src/ihub/security/`). Each limit is a policy with a rate and what it counts per:
   - sign-in start (asking for a code, starting Google sign-in): 30 per 10 minutes per client address, and 600 an hour for everyone together, which protects the mailbox that sends codes;
   - sign-in finish (entering a code, returning from Google): 60 per 10 minutes per client address;
   - token refresh: 600 per 10 minutes per client address;
   - CSV exports: 30 per 10 minutes per signed-in session;
   - Explore queries: 600 per 5 minutes per signed-in session.

   A refused call gets `429 Too Many Requests` with `Retry-After`.
2. **The algorithm is a sliding-window counter**: two counters per key (this window and the last), the last one weighted by how much of it still falls inside the window. Refused calls are counted, so a client that keeps hammering stays refused.
3. **Counters are kept where the app's data is**: in PostgreSQL (schema `security`) when `IHUB_DATABASE_URL` is set, so both API workers share them and a restart does not reset them; otherwise in a SQLite file (`IHUB_SECURITY_DB_PATH`).
4. **The client address is read from the right of `X-Forwarded-For`**, skipping the proxies listed in `IHUB_TRUSTED_PROXIES` (by default loopback and private ranges, where Nginx and the web server run). Nginx appends the browser's address; the web server passes the header on to the API. A forged header only adds entries to the left, which are never read.
5. **An address is locked after 10 wrong codes in 24 hours.** Codes that were later used correctly do not count. While locked, no code can be asked for or used, until 30 minutes after the last code with a wrong attempt expired; each further wrong code locks it again. The address gets an email saying so (with no link, and the reminder that iHub never asks for a code), and the lockout is written to the audit log under Administration.
6. **Security events go through an event bus.** Every event is logged as a warning (`ihub.security`); events for administrators (lockouts) are also written to the audit log. A refused call is logged at most once a minute per key, so a flood cannot flood the log.
7. `IHUB_RATE_LIMITS_ENABLED=false` switches the app's limits off (for a load test, for example). The lockout stays on: it is part of sign-in.

## Consequences

- The VM now has limits at two layers. The edge limit stops floods before they reach the app; the app's limits apply on every host and per session.
- Each limited call adds one or two small database statements. Expired counters are deleted every 10 minutes.
- People behind one shared address share the sign-in limits. The limits are set high enough for a busy morning at UNZA; the per-address code limits are what stop guessing.
- A person who mistypes 10 codes in a day waits 30 minutes or more. The email tells them why.
- The reporting area keeps its own per-user limits in memory (`ihub.reporting.limits`), which only protect against one person's runaway screen; moving them onto this limiter is left for later.
