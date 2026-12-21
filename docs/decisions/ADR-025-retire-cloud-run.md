# ADR-025: Retire Google Cloud Run; the virtual machine is the only host

- **Status:** Proposed; amended by [ADR-038](ADR-038-cloud-run-alongside-the-vm-with-private-data.md), which brings Cloud Run back beside the VM
- **Date:** December 14, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Supersedes:** [ADR-002](ADR-002-hosting.md) (hosting on Cloud Run); decision 8 of [ADR-023](ADR-023-hosting-on-a-virtual-machine.md), kept by [ADR-024](ADR-024-containers-and-postgresql-on-the-vm.md) (Cloud Run deployed by hand)

## Context

Since ADR-024 the app runs on the Ubuntu VM that the project was given: every merge to `main` is deployed there once CI passes, with PostgreSQL for the app's own data and a private folder for the staff roster and student extracts. Cloud Run was kept, deployed by hand only, in case the VM failed.

Keeping it had a cost. It meant a second deploy workflow, a service file, a setup script and code that behaved differently when `K_SERVICE` was set. Its disk is temporary, so it can hold neither accounts nor personal data, and everybody had to keep in mind which of the two hosts a document was describing. The anonymised student extracts may be kept only on the VM, under the Data Protection Act, 2021 (ADR-022).

## Decision

1. The VM is the only place iHub runs. `docs/DEPLOYMENT.md` describes it alone.
2. Everything that exists only for Cloud Run is removed **in one commit**, "Remove Cloud Run: the VM is the only host": the `Deploy` workflow (`deploy.yml`), the Pipeline's redeploy jobs, `deploy/service.yaml`, `scripts/gcp_setup.sh`, the `K_SERVICE` checks, the web app's `/health/ready` route, the `GCP_*` and `CLOUD_RUN_ENABLED` lines of `.env.example`, and the Cloud Run deployment guide.
3. Outside the repository, nothing is deleted. The GitHub repository variables (`GCP_*`, `IHUB_*`), the sign-in secrets, the `production` environment, the Google Cloud project and its `ihub-app` service all stay as they are. Nothing in the repository reads them any more.
4. The tag `cloud-run-final` marks the last commit of `main` that still has Cloud Run.

## Bringing Cloud Run back

If the VM fails for good:

1. Revert the removal commit through a pull request. It brings back the workflow, the service file, the guide and the checks, exactly as they were at `cloud-run-final`: `git revert <commit of "Remove Cloud Run: the VM is the only host">`. Merge it with a merge commit.
2. Run **Deploy** by hand (Actions → Deploy → Run workflow) and approve it in the `production` environment. Set the repository variable `CLOUD_RUN_ENABLED=true` if the weekly Pipeline should redeploy it too.
3. On Cloud Run, accounts live in a temporary SQLite file (ADR-018), quarterly reporting stays off (ADR-019), and the private files cannot be used.

## Consequences

- One host, one deploy path and one guide: there is less to read and less to keep in step.
- The weekly data no longer needs a redeploy: the server installs each new release itself.
- Google Cloud may still bill the idle `ihub-app` service (it scales to zero, and the free tier covers that). Deleting it is a separate decision for Lighton, who owns the project; it would make step 2 above recreate the service.
- If the VM is down, nothing serves the app until it is repaired or Cloud Run is brought back as above.
