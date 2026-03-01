# Google Drive → Google Cloud Storage Sync

This project syncs a Google Drive folder tree to Google Cloud Storage (GCS), preserving the directory structure. It uses a single Cloud Function (Gen2) triggered by Cloud Scheduler to recursively sync all files from a shared Drive folder to a GCS bucket.

The system supports all file types (Google-native formats like Docs/Sheets/Slides are skipped) and uses the Drive Changes API for efficient incremental syncs after the initial full scan.

## Overview

- Inputs: A Google Drive folder shared to a service account.
- Flow: Cloud Scheduler → Drive Sync function → reads Drive folder tree → writes to GCS archive bucket.
- Outputs: `gs://<ARCHIVE_BUCKET>/<folder>/<subfolder>/<filename>` preserving Drive's directory structure.

## Architecture

```mermaid
flowchart TD
  CS[Cloud Scheduler - CRON]
  DS[Drive Sync - Cloud Function Gen2 HTTP]
  GD[Google Drive Shared Folder]
  AB[(GCS Archive Bucket)]
  ST[State - sync_state.json]

  CS -->|HTTP POST OIDC| DS
  GD -->|read| DS
  DS -->|write| AB
  DS <-->|read/write| ST
```

## Requirements

- **Docker-based (recommended)**: Docker and Docker Compose only.
- **Local**: gcloud, Terraform ≥ 1.6, Python 3.11, uv, gsutil.
- APIs: run, cloudbuild, artifactregistry, drive (enabled via Terraform).
- Buckets: Choose globally unique names, e.g.:
  - `<project>-drive-archive-<region>-<env>`
- Service account: Share the Drive folder with `drive-sync-sa@<PROJECT_ID>.iam.gserviceaccount.com`.

## Google Drive Setup

1. Create or choose a folder to sync.
2. Share the folder to the service account `drive-sync-sa@<PROJECT_ID>.iam.gserviceaccount.com` (Viewer).
3. Retrieve folder ID: open the folder in Drive and copy the ID from the URL `https://drive.google.com/drive/folders/<FOLDER_ID>`.

## Setup (Docker — Recommended)

All operations run inside a Docker container. No local Terraform/gcloud/uv installation required.

1. Initial setup

```bash
cp .env.example .env
# Edit .env with your SOURCE_BUCKET_NAME

# Ensure shell scripts are executable
chmod +x scripts/*.sh
```

2. Authenticate with GCP (first time only; credentials are persisted in a Docker volume)

```bash
make auth
```

3. Configure Terraform variables (`terraform/terraform.tfvars`)

```
cp terraform/example.terraform.tfvars terraform/terraform.tfvars
# Edit terraform/terraform.tfvars with your project_id, region, bucket names, etc.
```

4. Build, plan, and deploy

```bash
make build      # Package function and upload to GCS
make init       # Initialize Terraform
make plan       # Review changes
make apply      # Deploy infrastructure
```

5. Manual trigger and logs

```bash
make trigger    # Manually run Drive Sync via Cloud Scheduler
make logs       # View recent Drive Sync logs
```

Other commands: `make shell` (interactive container shell), `make fmt`, `make validate`, `make destroy`.

## Setup (Local)

1. Configure Terraform variables (`terraform/terraform.tfvars`)

```
project_id             = "<PROJECT_ID>"
region                 = "<REGION>"             # e.g., asia-northeast1
archive_bucket_name    = "<ARCHIVE_BUCKET>"     # globally unique
source_bucket_name     = "<SOURCE_BUCKET>"      # for function zips
drive_folder_id        = "<FOLDER_ID>"
schedule_cron          = "0 * * * *"            # hourly (default)
notification_email     = "your-email@example.com"  # for alerts
```

2. Build & upload source

```
export SOURCE_BUCKET_NAME=<SOURCE_BUCKET>
scripts/build.sh
```

3. Deploy

```
cd terraform && terraform init && terraform apply
```

## Terraform Variables & tfvars Workflow

- Do not commit `terraform/terraform.tfvars`. Use `terraform/example.terraform.tfvars` as a template: copy to `terraform/terraform.tfvars` and customize per project/environment.
- Alternatives:
  - Environment variables `TF_VAR_<name>` (e.g., `TF_VAR_project_id`, `TF_VAR_archive_bucket_name`).
  - Pass a var file: `terraform apply -var-file=terraform/production.tfvars`.
- The build script writes `terraform/build.auto.tfvars` with the timestamped zip object name and `release_version`. Terraform auto-loads `*.auto.tfvars`. Do not edit or commit this file.
- Recommended (optional): configure a remote backend (e.g., GCS) for Terraform state when working in teams.

## Usage

What it does

- Syncs all files from a Google Drive folder to GCS, preserving the folder hierarchy.
- Supports all file types; skips Google-native formats (Docs, Sheets, Slides, etc.).
- Uses Drive Changes API for efficient incremental syncs (only changed files after initial scan).
- Handles Cloud Function timeouts gracefully by saving progress and resuming on next invocation.
- Archive-only: deletions in Drive are not propagated to GCS.

Typical run (scheduled)

1. Cloud Scheduler invokes the Drive Sync function at your cadence.
2. Drive Sync scans the shared Drive folder tree (initial) or fetches changes (incremental).
3. New/updated files are downloaded from Drive and uploaded to GCS with metadata.
4. State is saved to `gs://<ARCHIVE_BUCKET>/state/sync_state.json`.

Manual trigger

```
gcloud scheduler jobs run drive-sync-schedule --location <REGION>
```

Outputs

- Archive path: `gs://<ARCHIVE_BUCKET>/<folder>/<subfolder>/<filename>` (mirrors Drive structure).
- Metadata on synced objects: `drive_file_id`, `drive_modified_time`, `drive_parent_id`, `sync_source`, `synced_at`.

Behavior details

- Incremental sync: After the initial full scan, only files changed since the last sync are processed via the Drive Changes API.
- Duplicate avoidance: Files are skipped if GCS already has a version with the same or newer `drive_modified_time`.
- Timeout handling: Large folder trees are scanned via BFS with progress saved to state. Subsequent invocations resume from where the last run stopped.
- Google-native files: Docs, Sheets, Slides, Forms, Drawings, etc. are skipped (cannot be downloaded via `files.get_media`).

Monitoring and Notifications

```
# Drive Sync logs
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="drive-sync"' --limit=50
```

Email notifications are automatically sent to the configured `notification_email` address for:

- Drive Sync successful completion (once per execution)
- Drive Sync errors

Note: Initial notifications may arrive in spam/junk folder. Add `ErrorReportingNotifications-noreply@google.com` to your contacts to ensure delivery.

## Configuration (key toggles)

All environment variables are set via Terraform in `terraform/functions.tf`:

- `BUCKET_NAME`: Target GCS bucket for synced files.
- `DRIVE_FOLDER_ID`: Google Drive folder ID to sync.
- `MAX_FILES_PER_RUN`: Max files to process per invocation (default: `500`). Useful for controlling cost and timeout behavior.
- `TIMEOUT_SECONDS`: Soft timeout in seconds for graceful shutdown (default: `480`). Should be less than the Cloud Function hard timeout (540s).
- `LOG_LEVEL`: Control verbosity (`INFO`, `DEBUG`, etc.). Default: `INFO`.

Terraform variables:

- `schedule_cron`: Cloud Scheduler cadence (default: `0 * * * *`, hourly).
- `notification_email`: Email address for Cloud Monitoring alerts.

## Troubleshooting

### Error 409: Bucket already exists

If you encounter this error during `terraform apply` (or `make apply`):

```
Error: googleapi: Error 409: Your previous request to create the named bucket succeeded and you already own it., conflict
```

**Cause**: The GCS bucket already exists but is not tracked in the Terraform state file. This commonly happens when:
- Switching from local Terraform to Docker-based workflow (new `terraform init` creates an empty state)
- A previous `terraform apply` was interrupted after bucket creation but before state was saved

**Solution 1 (Recommended)**: Import the existing buckets into Terraform state

Import whichever bucket(s) the error mentions:

```bash
# Docker workflow
make shell
terraform -chdir=terraform import google_storage_bucket.archive <ARCHIVE_BUCKET_NAME>
terraform -chdir=terraform import 'google_storage_bucket.source[0]' <SOURCE_BUCKET_NAME>
terraform -chdir=terraform plan   # Verify no errors
exit

# Local workflow
cd terraform
terraform import google_storage_bucket.archive <ARCHIVE_BUCKET_NAME>
terraform import 'google_storage_bucket.source[0]' <SOURCE_BUCKET_NAME>
terraform plan
```

**Solution 2**: Use the existing source bucket without Terraform management

Add to `terraform/terraform.tfvars`:

```hcl
create_source_bucket = false
```

Then run `make apply` (or `terraform apply`). Note: this only applies to the source bucket.

### Debugging Sync Issues

1. Check logs: `gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="drive-sync"' --limit=50`
2. Check state: `gsutil cat gs://<ARCHIVE_BUCKET>/state/sync_state.json`
3. Check object metadata: `gcloud storage objects describe gs://<ARCHIVE_BUCKET>/<path> --format="json(metadata)"`
4. Set `LOG_LEVEL=DEBUG` in Terraform config and redeploy for verbose output.

## Notes

- The system is designed with future GCS → Drive reverse sync (Phase 2) in mind. Each synced object stores `sync_source` metadata for loop prevention.
- Eventarc and Pub/Sub APIs are kept enabled in Terraform for Phase 2 readiness.
