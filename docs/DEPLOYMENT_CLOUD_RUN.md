# Deploying iHub to Google Cloud Run

Cloud Run runs iHub beside the VM ([ADR-038](decisions/ADR-038-cloud-run-alongside-the-vm-with-private-data.md)). The VM guide is [DEPLOYMENT.md](DEPLOYMENT.md). Cloud Run is deployed **by hand only**: a merge never restarts it.

## What runs where

| Part | On Cloud Run |
|---|---|
| Front end (`web/Dockerfile`) | The public container, port 8080 |
| API (`Dockerfile.api`) | Beside it, on `localhost:8000` only |
| Research data (`ihub.duckdb`) | Built into the API image from the newest `data-*` release |
| Student extracts, Moodle logs, staff roster | Private bucket `GCP_PRIVATE_BUCKET`, mounted read-only at `/private` |
| Accounts, saved charts, security events | `/tmp`: lost when the instance is replaced |
| Quarterly reporting | Off (ADR-019) |

## One-off set-up (the project owner)

1. In Cloud Shell, signed in as the project owner: `bash scripts/gcp_setup.sh`. It is safe to re-run. It switches on the APIs, makes the image repository, the two service accounts, the keyless sign-in for GitHub (limited to `main`), a budget alert and the private bucket, and prints the GitHub variables.
2. In GitHub (repository → Settings → Secrets and variables → Actions), set the variables it printed: `GCP_PROJECT_ID`, `GCP_REGION`, `GCP_WIF_PROVIDER`, `GCP_DEPLOY_SA`, `GCP_RUNTIME_SA` and `GCP_PRIVATE_BUCKET`. The sign-in variables and secrets (`IHUB_AUTH_SECRET`, `IHUB_GOOGLE_CLIENT_ID`, `IHUB_GOOGLE_CLIENT_SECRET`, `IHUB_SMTP_*`, `IHUB_PUBLIC_URL`, `IHUB_ALLOWED_EMAIL_DOMAIN`, `IHUB_BOOTSTRAP_ADMINS`) were kept from before ADR-025.
3. Fill in who gave permission for the private data, when, in what form and on what conditions, in ADR-038. Do not upload private files before that.

## Uploading the private files

From Cloud Shell, never through GitHub, with the same folder layout as the VM's `data/private`:

```bash
BUCKET=<GCP_PRIVATE_BUCKET>
gcloud storage cp students/*.xlsx "gs://$BUCKET/students/"
gcloud storage cp learning/*.csv  "gs://$BUCKET/learning/"
gcloud storage cp staff_roster.csv "gs://$BUCKET/staff_roster.csv"
gcloud storage ls -r "gs://$BUCKET"
```

The app usually sees new or changed files within a minute; run Deploy again if it does not. To take the data down: `gcloud storage rm -r "gs://$BUCKET/**"`.

## Deploying

1. Merge the change into `main` first: the keyless sign-in only works for `main`.
2. Actions → **Deploy** → Run workflow. Leave *ref* empty for the latest `main`, or give an older commit to roll back.
3. Approve the run in the `production` environment.
4. The run summary gives the address. It checks `/health/ready` and `/overview` before it reports success.

While a new version starts, Cloud Run keeps the old one serving, so a deploy causes no downtime. Accounts made on the old instance are lost, though: sign in again, and set up the second step again.

## Checking it

- `https://<service>.run.app/health/ready` answers `{"status":"ok", ...}`.
- Sign in as an admin, complete the second step, then open Students, Learning and `/explore/build`. Each should show data, not "No data is loaded here yet".
