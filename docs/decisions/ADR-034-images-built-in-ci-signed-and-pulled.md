# ADR-034: Images built once in CI, scanned, signed and pulled by the server

- **Status:** Proposed
- **Date:** December 18, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Supersedes:** decision 2 of [ADR-024](ADR-024-containers-and-postgresql-on-the-vm.md) (images built on the server), which stays as the fallback
- **Related:** [ADR-028](ADR-028-security-baseline-and-threat-model.md) (rows 6, 15 and 20)

## Context

Each deploy built both images on the server. Its slow disk made a deploy take over an hour, past GitHub's 45-minute limit; the limit was raised to 6 hours as a stopgap. Nothing scanned the images, and nothing recorded what was in them. The base images were named by tag, so two builds of one commit could start from different bytes. The server could not tell an image built from this repository's `main` from any other.

## Decision

1. **A new workflow, Images (`.github/workflows/images.yml`), builds each image once.** It runs after CI passes on a push to `main`, every Monday (so fixes to the base images and system packages arrive without a commit), and by hand. It builds only the newest `main`. For each of `ihub-api` and `ihub-web` it:
   - builds with BuildKit, reusing GitHub's layer cache;
   - writes an SPDX SBOM with syft;
   - scans with Trivy. **Any CRITICAL vulnerability that has a fix stops the run**, so nothing is published or deployed;
   - pushes to GitHub's registry as `ghcr.io/datalab-unza/<image>:<commit>`, using the job's own token;
   - **signs it with cosign, keyless.** GitHub's OIDC token gets a short-lived certificate naming this workflow, this repository and this commit, and the signature is recorded in Sigstore's public transparency log. No signing key exists to be stolen. The SBOM is attached as a signed attestation;
   - checks the signature exactly as the server will.
2. **The server pulls instead of building.** Deploy to VM now runs when Images succeeds. The server's `deploy.sh` (in pull mode, the default) runs `cosign verify` on each image. The image must be signed by `images.yml` on `refs/heads/main` of `DataLab-UNZA/ihub-data-analytics-platform`, for the commit being deployed, with GitHub's OIDC issuer. Only then is it pulled, **by the digest that was signed**, and tagged `ihub-<name>:<commit>` for the unchanged `compose.yaml`. A missing image, an unsigned one or one signed any other way stops the deploy before anything changes. The rest is unchanged: the health-gated switch, the rollback and the clean-up of ADR-024.
3. **Building on the server stays as the fallback**, `ihub-deploy <commit> build`. It is used when the deploy is run by hand with **build** ticked, or when the server has no cosign yet (a server installed before this ADR, until `install.sh` runs again). Each such deploy shows a warning on the run's summary page.
4. **`install.sh` installs cosign v3.1.7**, pinned by version and SHA-256, so a changed download is refused.
5. **Base images are pinned by digest** (`python:3.12-slim@sha256:…`, `node:24-slim@sha256:…`, `ghcr.io/astral-sh/uv:0.11@sha256:…`). Dependabot moves the digests weekly, through a reviewed pull request. `Dockerfile.api` sets `UV_COMPILE_BYTECODE_TIMEOUT=600`, because compiling bytecode can pass uv's 60 s default on a slow disk.
6. **The deploy job keeps GitHub's 6-hour limit.** A pull takes minutes, but until the packages are public and the server has cosign, every deploy builds on the server, which takes over an hour (a 30-minute limit cut the first deploy after this change off).
7. **The stack test (`tests/vm/stack_test.sh`) proves the server side.** It uses a local registry and a test key in place of GitHub's registry and keyless signing. A pull is refused, with nothing changed, for an unsigned image, an image signed with another key and a missing image. An image signed with the trusted key is pulled by its digest and serves. `IHUB_TEST_COSIGN_KEY` switches the test key on; `ihub-deploy` never sets it.

## Consequences

- A deploy takes minutes instead of over an hour, and the images the server runs are the ones that were scanned.
- **One step by an organisation owner after the first Images run:** GitHub creates the `ihub-api` and `ihub-web` packages as private. Make both public (repository → Packages → the package → Package settings → Change visibility), as the repository is, so the server can pull without a stored credential. Until then a pull deploy fails, the running release stays, and a by-hand **build** deploy still works.
- **Run `sudo ./install.sh` on the server once** after this is merged, to install cosign. Until then deploys build on the server, with a warning.
- Pushing to Google Artifact Registry, which the plan put here, moves to M9 (Cloud Run as a standby), the first module that needs it.
- The web image moves from Node.js 20 to 24, the long-term release, and so does CI's web job. Node.js 20 reached its end of life in April 2026: its last image still carries CRITICAL flaws with fixes (in gnutls, perl and npm's own packages) that the gate rightly refuses. Running the app locally still needs only Node.js 20.9 or later.
- A vulnerability with no fix, or a HIGH one, does not stop a release. Trivy's output on the run shows them; M14's final scan reviews them.
- The server's outbound access must reach `ghcr.io` and Sigstore (`tuf-repo-cdn.sigstore.dev`, for cosign's trusted root). It already reaches GitHub.
