#!/usr/bin/env bash
set -euo pipefail

# Build and package the Drive Sync Cloud Function using uv vendoring

ROOT_DIR=$(cd "$(dirname "$0")/.." && pwd)
FN_DIR="$ROOT_DIR/functions"
# Source bucket to upload zips; must be set via env
if [ -z "${SOURCE_BUCKET_NAME:-}" ]; then
  echo "ERROR: SOURCE_BUCKET_NAME env var is not set."
  echo "Set it to your function source bucket name, e.g.:"
  echo "  export SOURCE_BUCKET_NAME=drive-sync-source-<your-project>"
  exit 1
fi
SRC_BUCKET="$SOURCE_BUCKET_NAME"
TS=$(date +%Y%m%d%H%M%S)

cd "$FN_DIR"

# Sync and vendor dependencies into ./vendor
uv sync
# Export runtime requirements for Cloud Functions buildpack to install on Linux
uv export --no-hashes > requirements.txt

echo "Packaging drive-sync-$TS.zip (excluding vendor/.venv)..."
zip -r "$ROOT_DIR/drive-sync-$TS.zip" . -x "*.pyc" "__pycache__/*" "vendor/*" ".venv/*"

# Upload zip to source bucket
echo "Uploading to gs://$SRC_BUCKET/drive-sync-$TS.zip..."
gsutil cp "$ROOT_DIR/drive-sync-$TS.zip" "gs://$SRC_BUCKET/drive-sync-$TS.zip"

# Write Terraform auto tfvars with zip object name and release version
cat > "$ROOT_DIR/terraform/build.auto.tfvars" <<EOF
drive_sync_zip_object = "drive-sync-$TS.zip"
release_version       = "$TS"
EOF

echo "Build complete: drive-sync-$TS.zip"
echo "Terraform vars written to terraform/build.auto.tfvars"
echo "Uploaded to: gs://$SRC_BUCKET/drive-sync-$TS.zip"
