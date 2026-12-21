# ADR-038: Bring Cloud Run back beside the VM, with the private data in a private bucket

- **Status:** Proposed
- **Date:** December 21, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Amends:** [ADR-025](ADR-025-retire-cloud-run.md) (Cloud Run retired), and where the private files may live in [ADR-012](ADR-012-school-output-from-the-staff-roster.md), [ADR-022](ADR-022-student-records-dashboard.md) and [ADR-036](ADR-036-learning-analytics-from-moodle-logs.md)

## Context

The team has been told that it may deploy iHub with all its data, including the anonymised student extracts, the Moodle activity logs and the staff roster. That permission must be recorded here before the private files are uploaded: **who gave it, on what date, in what form (for example an email), and on what conditions**. Until those four facts are filled in below, nothing private may be put in the bucket.

- Permission given by: _to be filled in_
- Date and form: _to be filled in_
- Conditions: _to be filled in_

The team also wants iHub on Google Cloud Run again, beside the VM. The `ihub-app` service, the Google Cloud project, the keyless sign-in from GitHub (Workload Identity Federation, limited to `main`) and the GitHub settings were all kept when Cloud Run was retired (ADR-025), so it can come back without new keys.

## Decision

1. **Cloud Run comes back, deployed by hand only.** `.github/workflows/deploy.yml` runs from Actions → Deploy → Run workflow, on `main`, and waits for approval in the `production` environment. It never runs on a push, so a merge cannot restart the service in the middle of a demonstration. The Pipeline does not redeploy it.
2. **The VM is untouched.** Its files, workflow and server are unchanged. The "Deploy to VM" workflow may be switched off and on in GitHub's Actions settings (it was switched off on December 21, 2026, at the team's request); that is a setting, not a change to the repository.
3. **The research data is built into the API image**, as before: the newest `data-*` release's `ihub.duckdb`, which holds public research metadata only. The workflow refuses to build if `data/` holds anything else.
4. **The private files live in a private Cloud Storage bucket**, `GCP_PRIVATE_BUCKET` (made by `scripts/gcp_setup.sh` as `<project>-private`):
   - in `africa-south1` (Johannesburg), with uniform access and public access prevention;
   - readable only by the app's runtime account (`roles/storage.objectViewer`), and by the project's owners who upload the files;
   - mounted read-only at `/private` in the API container (`students/`, `learning/`, `staff_roster.csv`), through the same settings the VM uses (`IHUB_STUDENT_RECORDS_DIR`, `IHUB_LEARNING_LOGS_DIR`, `IHUB_STAFF_ROSTER_PATH`);
   - uploaded by a person, from Cloud Shell or the console, never through GitHub. The files never enter an image, a release asset, a workflow log or the repository.
5. **Everything else about the private data is unchanged.** The data is pseudonymised on read, small groups are suppressed (under 5 people hidden, shares need 10), only aggregates are shown, and `students:read` and `learning:read` need the second sign-in step.
6. **Cloud Run's disk is temporary.** Accounts, saved charts and security events live in `/tmp` (`IHUB_ALLOW_EPHEMERAL_AUTH=true`), and are lost when the instance is replaced: a deploy, or a scale to zero after a quiet spell. The bootstrap admins can always sign in again. Quarterly reporting stays off there (ADR-019).

## Consequences

- There are two hosts again, so documents must say which one they mean. `docs/DEPLOYMENT.md` stays the VM guide, and `docs/DEPLOYMENT_CLOUD_RUN.md` is the Cloud Run guide.
- The private data leaves the VM for a Google data centre in South Africa. This is allowed only under the permission recorded above; if it is withdrawn, empty the bucket (`gcloud storage rm -r gs://<bucket>/**`) and redeploy.
- People who sign up on Cloud Run lose their account, second-step set-up and saved charts whenever the instance is replaced. Cloud SQL would fix this, at a monthly cost; that is a separate decision.
- Cloud Run scales to zero, so the first visit after a quiet spell takes a few seconds while the instance starts.
