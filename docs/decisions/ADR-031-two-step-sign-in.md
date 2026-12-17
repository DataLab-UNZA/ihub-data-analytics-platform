# ADR-031: Two-step sign-in, session control and account notices

- **Status:** Proposed
- **Date:** December 17, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Related:** [ADR-010](ADR-010-token-authentication-and-rbac.md) (sign-in and roles), [ADR-028](ADR-028-security-baseline-and-threat-model.md) (rows 3, 4, 5, 9, 11 and 14), [ADR-030](ADR-030-rate-limits-and-lockout-in-the-app.md) (rate limits)

## Context

Signing in to iHub needs only an email inbox or a Google account. Whoever gets into that mailbox gets everything the account's role allows. For most people that is public research data. For administrators, executives and unit heads it is also student records, named staff, quarterly reporting oversight and control over other people's access. Those accounts are the ones that whale-phishing and spear-phishing aim at, and an insider with a stolen session could do the most harm through them.

A person also had no way to see where they were signed in, or to sign out a lost laptop, and a role change took effect only when the old access token expired.

## Decision

1. **A second step with an authenticator app (TOTP, RFC 6238)** for the permissions in `rbac.SECOND_FACTOR_PERMISSIONS`: `users:manage`, `students:read`, `members:read`, `reporting:manage` and `reporting:overview`. Today that means the admin, executive and unit-head roles.
   - Six digits, a 30-second step, one step either side allowed for clock drift; a code that was already used (or an earlier one) is refused, so a code seen over a shoulder cannot be replayed.
   - The standard (and every authenticator app) uses HMAC-SHA-1. SHA-1's collision weakness does not affect HMAC, so this is an accepted use; iHub uses SHA-1 nowhere else.
   - Set-up is under **My account → Two-step sign-in**: a QR code (an SVG drawn by the API with `segno`) and the same key as text. The first correct code turns it on, ends every earlier session and gives ten one-time recovery codes, shown once.
   - Five wrong codes lock the second step for 15 minutes (`429`).
2. **Enforcement.** A route needing one of those permissions answers `403` with the header `X-iHub-Reason: second_factor_required` unless the access token's `amr` claim includes `otp`; the web app then sends the user to set it up. Signing in with a password-less method (email code or Google) gives a short-lived signed ticket instead of tokens when the account has the app, and `/api/auth/second-step` swaps the ticket and a code (or a recovery code) for tokens. `IHUB_REQUIRE_SECOND_FACTOR=false` switches the requirement off (development and tests only).
3. **The app keys are encrypted at rest** with AES-GCM, under a key derived from `IHUB_AUTH_SECRET`. Recovery codes are kept only as HMAC hashes. Rotating `IHUB_AUTH_SECRET` therefore makes every stored key unreadable: everyone with two-step sign-in sets it up again (the app says so), or an administrator resets it.
4. **Sessions** (refresh-token families) are listed on the account page, with the time each started and was last used, and any other one can be signed out. Turning two-step sign-in on or off, an administrator's reset, and a **role change** sign the user out everywhere, so a new role takes effect at once.
5. **Account notices by email** (when mail is configured):
   - a new sign-in to an account with a sensitive role, saying whether it passed the second step;
   - a role change, to every administrator and to the user;
   - two-step sign-in turned on, off or reset.

   Every iHub email, sign-in codes included, says that iHub never asks for a code by phone, email or message, and links only to the site's own address (`IHUB_PUBLIC_URL`). A notice that cannot be sent is logged and does not stop the action.
6. **Lost phone:** a recovery code, or an administrator's **Reset** on Users & roles (audited, and the user is told by email).

## Consequences

- After this release is deployed, administrators, executives and unit heads must set up two-step sign-in before their sensitive pages work. Everyone else is unaffected.
- Losing the phone and the recovery codes needs another administrator. With one administrator, keep the recovery codes safe, or set `IHUB_REQUIRE_SECOND_FACTOR=false` for long enough to sign in and reset.
- Two new tables (`second_factors`, and a `second_factor` column on `refresh_tokens`) are created on first use in SQLite and PostgreSQL.
- Approximate place and browser are not in the sign-in notice: the app does not look addresses up in a third-party service, and the browser string is easy to forge.
