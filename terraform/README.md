# Terraform Deployment

## Variables

Set via `terraform.tfvars` or `-var` flags. Purpose of each:

- `project_id`: Your GCP project identifier; used by all resources and API enablement.
- `region`: Region for Functions/Scheduler and bucket locations (e.g., `asia-northeast1`).
- `archive_bucket_name`: GCS bucket for synced files (preserves Drive folder structure).
- `source_bucket_name`: Bucket that hosts function source zips built by `scripts/build.sh`.
- `create_source_bucket`: If `true`, Terraform creates `source_bucket_name`; set `false` to reuse an existing bucket.
- `drive_folder_id`: ID of the Drive folder (shared to the service account) to sync.
- `schedule_cron`: Cloud Scheduler cadence for invoking the Drive Sync function.
- `drive_sync_zip_object`: GCS object name of the Drive Sync source zip (set by build script).
- `release_version`: Arbitrary string (set by build script) to force a new revision deploy.
- `notification_email`: Email address for Cloud Monitoring notifications.

Example `terraform.tfvars`:

```
project_id          = "my-gcp-project"
region              = "asia-northeast1"
archive_bucket_name = "drive-archive-my-gcp-project"
source_bucket_name  = "drive-sync-source-my-gcp-project"
drive_folder_id     = "0ABCDxyzEFG..."
schedule_cron       = "0 * * * *"
notification_email  = "user@example.com"
```

## Build & Deploy

1. Build function source (see `scripts/build.sh`). The script writes a timestamped zip and `terraform/build.auto.tfvars`.
2. If `SOURCE_BUCKET_NAME` env var is set, the zip is uploaded automatically. Otherwise, upload manually.
3. `terraform init && terraform apply` — Terraform reads `terraform/build.auto.tfvars` and redeploys with the new source object and `release_version`.

## Notes

- Cloud Scheduler uses OIDC to call the Drive Sync function; ensure the Drive folder is shared to the service account email.
- If reusing an existing source bucket, set `create_source_bucket=false` in `terraform.tfvars` and provide its name in `source_bucket_name`.
- Edit `time_zone` or `schedule_cron` to change frequency.
- Rebuilds produce new zip names; Terraform uses them to force a new revision deploy. Alternatively, set `release_version` manually to trigger redeploys.
