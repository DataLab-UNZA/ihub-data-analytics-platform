# ADR-029: HTTPS on the VM with a free Let's Encrypt certificate

- **Status:** Proposed
- **Date:** December 17, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Related:** [ADR-024](ADR-024-containers-and-postgresql-on-the-vm.md) (the VM stack), [ADR-028](ADR-028-security-baseline-and-threat-model.md) (rows 2, 10, 11 and 18)

## Context

The VM served iHub over plain HTTP at `http://102.210.96.160`, so anyone on the path could:
- read sign-in codes, tokens and pages;
- change them on the way;
- copy a session.

Google sign-in needs HTTPS. The server has no domain name of its own, and certificate authorities do not issue free certificates for a bare address that browsers trust.

## Decision

1. **The name is `102-210-96-160.sslip.io`.** sslip.io is a public DNS service that answers every name of that form with the address in it, so the name points at the server with no DNS to manage. Every name under it resolves to this same server, so no other site can set cookies for it. A UNZA name (for example `ihub.unza.zm`) can replace it later with the same command.
2. **Let's Encrypt issues the certificate** through the HTTP-01 challenge. certbot, from its official image, runs as the `certbot` job of the Compose stack. It writes the challenge files into a folder that Nginx serves on port 80. No email account, DNS access or open port beyond 80 and 443 is needed.
3. **`ihub-cert` runs it** (`deploy/vm/ihub-cert`, installed by `install.sh`). `sudo ihub-cert issue <name> <email>`:
   - checks that Nginx serves the challenge folder before asking, since Let's Encrypt allows only 5 failed attempts an hour;
   - gets the certificate;
   - switches Nginx to HTTPS;
   - sets `IHUB_PUBLIC_URL` to the HTTPS address and restarts the API and web app;
   - installs a timer that renews twice a day (certbot acts only when under 30 days are left) and reloads Nginx.
4. **Nginx chooses its configuration when it starts** (`deploy/vm/nginx/select-site.sh`). With a certificate:
   - **Port 80** answers only the challenge and the health check, and redirects everything else to `https://<name>`.
   - **Port 443:**
     - Mozilla's "intermediate" settings: TLS 1.2 and 1.3 only, forward-secret ciphers, no session tickets;
     - HTTP/2;
     - HSTS for two years (no `includeSubDomains` or preload, because the name is not ours to commit);
     - any other host name, the bare address included, is redirected to the certificate's name.

   Without a certificate, it serves the app on port 80 as before. The same images therefore run on a fresh server, in CI and after HTTPS is on, and a deploy never breaks HTTPS.
5. **Cookies:** sign-in cookies are already `Secure` whenever Nginx reports HTTPS (`web/src/lib/session.js:isSecure`), `HttpOnly` and `SameSite=Lax`. The plan proposed the `__Host-` name prefix. It is not used:
   - Its protection, against a sibling subdomain setting cookies, adds nothing here (decision 1).
   - It would need different cookie names over HTTP and HTTPS in every route that reads them.

## Fallback

If Let's Encrypt cannot reach port 80 from the internet (a UNZA firewall, say), `ihub-cert issue` stops at certbot's error and nothing changes. The fallback in the hardening plan (M2-B) then applies:
- Nginx admits only UNZA's address ranges;
- the VM states that it is unencrypted;
- the Cloud Run standby (M9) becomes the public HTTPS address.

It is recorded here if it is ever used.

## Consequences

- People reach iHub at `https://102-210-96-160.sslip.io`, and `http://` addresses redirect there.
- The pages, tokens and codes are encrypted in transit, and browsers refuse a plain-HTTP imitation for two years (HSTS).
- Google sign-in needs `https://<name>/auth/google/callback` added to the OAuth client's redirect URIs in Google Cloud Console; `ihub-cert issue` prints it.
- sslip.io is a third party: if it stopped answering, the name would not resolve until a UNZA name replaced it. The certificate, the keys and the traffic never pass through it.
- Tests: `tests/vm/stack_test.sh` puts a self-signed certificate where Let's Encrypt's goes. It checks HTTPS, HSTS, HTTP/2, the protocol versions, the redirect, the challenge folder and a renewal's reload. `web/tests/session.test.mjs` checks the cookie flags.
