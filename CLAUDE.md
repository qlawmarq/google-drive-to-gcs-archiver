# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Google Cloud Platform (GCP) automation system that syncs a Google Drive folder tree to Google Cloud Storage (GCS), preserving the directory structure. It uses a single Cloud Function (Gen2) orchestrated via Terraform:

- **Drive Sync** (`main.py`): HTTP-triggered function (via Cloud Scheduler) that recursively syncs a Google Drive folder to a GCS bucket. Uses the Drive Changes API for efficient incremental syncs after the initial full scan.

The system supports all file types (skipping Google-native formats like Docs/Sheets/Slides) and is designed with future GCS → Drive reverse sync (Phase 2) in mind.

## Architecture

```
Cloud Scheduler (CRON) → HTTP POST (OIDC) → drive-sync Cloud Function
                                                  ├── Google Drive (read)
                                                  └── GCS Archive Bucket (write)
```

- **Data Flow**: Google Drive → Drive Sync Function → Archive Bucket
- **Entry Point**: `main.py:drive_sync()` (HTTP function)
- **State**: `gs://<ARCHIVE_BUCKET>/state/sync_state.json` (Changes API token, BFS queue, folder cache)
- **Infrastructure**: All resources defined in `terraform/` (GCS buckets, Cloud Function, IAM, Cloud Scheduler)

## Development Commands

### Docker-based Development (Recommended)

Requires only Docker and Docker Compose.

```bash
# Initial setup
cp .env.example .env
# Edit .env with your SOURCE_BUCKET_NAME

# GCP authentication (first time only)
make auth

# Build & deploy workflow
make build      # Package function and upload to GCS
make init       # Initialize Terraform
make plan       # Review changes
make apply      # Deploy infrastructure

# Other commands
make shell      # Interactive shell in container
make fmt        # Format Terraform files
make validate   # Validate Terraform configuration
make destroy    # Tear down infrastructure
```

### Prerequisites (Local Development without Docker)

- Python 3.11+ with `uv` package manager
- Terraform ≥ 1.6
- `gcloud` CLI configured with your GCP project
- `gsutil` for bucket operations

### Build & Package Function

```bash
# Set your source bucket first (globally unique name)
export SOURCE_BUCKET_NAME=drive-sync-source-<project>

# Build function, upload ZIP to GCS, and generate terraform/build.auto.tfvars
scripts/build.sh
```

The build script:

- Runs `uv sync` to install dependencies
- Exports `requirements.txt` for Cloud Functions buildpack
- Creates timestamped ZIP: `drive-sync-YYYYMMDDHHMMSS.zip`
- Uploads to `gs://$SOURCE_BUCKET_NAME/`
- Writes `terraform/build.auto.tfvars` with zip object name and release version

### Local Development

```bash
cd functions

# Install dependencies (creates .venv)
uv sync

# Activate virtual environment
source .venv/bin/activate

# Run function locally (using functions-framework)
functions-framework --target=drive_sync --source=main.py --debug

# Test from another terminal
curl http://localhost:8080
```

### Lint, Format & Type Check

```bash
cd functions

# Lint (auto-fix safe issues)
uv run ruff check --fix .

# Format
uv run ruff format .

# Type check (ty is beta; some false positives expected)
uv run ty check .

# CI-style check (no modifications)
uv run ruff check . && uv run ruff format --check .
```

### Deploy Infrastructure

```bash
cd terraform

# First time: copy example tfvars and customize
cp example.terraform.tfvars terraform.tfvars
# Edit terraform.tfvars with your project_id, region, bucket names, drive_folder_id, etc.

# Initialize Terraform
terraform init

# Plan changes
terraform plan

# Apply infrastructure
terraform apply
```

### Manual Testing

```bash
# Trigger Drive Sync manually via Cloud Scheduler
gcloud scheduler jobs run drive-sync-schedule --location <REGION>

# View logs
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="drive-sync"' --limit=50

# Verify GCS folder structure
gsutil ls -r gs://<ARCHIVE_BUCKET>/

# Check object metadata
gcloud storage objects describe gs://<ARCHIVE_BUCKET>/<path> --format="json(metadata)"
```

## Key Configuration Variables

All environment variables are set via Terraform in `terraform/functions.tf`:

- `BUCKET_NAME`: Target GCS bucket for synced files
- `DRIVE_FOLDER_ID`: Google Drive folder ID to sync
- `MAX_FILES_PER_RUN`: Max files to process per invocation (default: `500`)
- `TIMEOUT_SECONDS`: Soft timeout for graceful shutdown (default: `480`)
- `LOG_LEVEL`: Logging verbosity (`INFO`, `DEBUG`, etc.)

### Notifications (`terraform/monitoring.tf`)

- `notification_email`: Email address for Cloud Monitoring alerts
- Notifications sent for sync completion and errors

## Important Implementation Details

### Sync Strategy

- **Initial Sync**: BFS traversal of the Drive folder tree. Progress (BFS queue) is saved to state so it can resume across invocations if timeout is reached.
- **Incremental Sync**: Uses Drive Changes API with a saved page token. Only processes files that have changed since the last sync.
- **Archive-only**: Deletions in Drive are not propagated to GCS.

### State Management

- State stored at `gs://<BUCKET>/state/sync_state.json`
- Contains: Changes API token, sync mode, BFS queue (for initial scan), folder cache, stats
- Folder cache maps Drive folder IDs to (name, parent_id) for efficient path resolution

### Path Resolution

- Drive files have parent folder IDs but no full path
- The function walks up the parent chain using the folder cache to build the GCS path
- Root folder (`DRIVE_FOLDER_ID`) is not included in the GCS path

### GCS Metadata (Phase 2 preparation)

Each synced object has custom metadata:

- `drive_file_id`: Original Drive file ID
- `drive_modified_time`: Last modified time in Drive
- `drive_parent_id`: Parent folder ID in Drive
- `sync_source`: `"google-drive"` (for Phase 2 loop prevention)
- `synced_at`: Timestamp of sync

### Google Native Files

Google Docs, Sheets, Slides, Forms, Drawings, etc. are skipped (they cannot be downloaded directly via `files.get_media`).

### Timeout Handling

- Cloud Function timeout: 540s, soft limit set to 480s
- `MAX_FILES_PER_RUN` (default: 500) limits per-invocation work
- BFS queue is persisted so initial scan resumes on next invocation

### Dependency Management

- Uses **uv** for fast Python dependency resolution
- `pyproject.toml`: Source of truth for dependencies
- `requirements.txt`: Auto-generated by `uv export --no-hashes` for Cloud Functions buildpack
- Never manually edit `requirements.txt`

### Terraform State

- `terraform/build.auto.tfvars`: Auto-generated by build script, DO NOT edit or commit
- `terraform/terraform.tfvars`: User-specific config, DO NOT commit (use `example.terraform.tfvars` as template)

## Service Account Permissions

- Service account: `drive-sync-sa@<PROJECT_ID>.iam.gserviceaccount.com`
- Share Google Drive folder with this account (Viewer minimum)
- IAM roles managed in `terraform/iam.tf`

## Common Workflows

### Adding New Dependencies

```bash
cd functions
uv add <package-name>
# Then rebuild: scripts/build.sh
```

### Changing Configuration

1. Edit `terraform/terraform.tfvars` for Terraform variables
2. Edit `terraform/functions.tf` for function environment variables
3. Run `terraform apply`

### Testing Changes Locally

1. Modify Python code in `functions/`
2. Use `functions-framework` to run locally
3. Build and deploy: `scripts/build.sh && cd terraform && terraform apply`

### Debugging Sync Issues

1. Check logs: `gcloud logging read '...' --limit=50`
2. Check state: `gsutil cat gs://<BUCKET>/state/sync_state.json`
3. Check metadata: `gcloud storage objects describe gs://<BUCKET>/<path>`
4. Set `LOG_LEVEL=DEBUG` in Terraform and redeploy
