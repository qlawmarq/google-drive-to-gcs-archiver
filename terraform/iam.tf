resource "google_service_account" "drive_sync_sa" {
  account_id   = "drive-sync-sa"
  display_name = "drive Sync Service Account"
}

# Storage permissions scoped to archive bucket only (least privilege)
resource "google_storage_bucket_iam_member" "sa_archive_object_admin" {
  bucket = google_storage_bucket.archive.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.drive_sync_sa.email}"
}

# Invoke permission for 2nd gen Functions (Cloud Run under the hood)
resource "google_project_iam_member" "sa_run_invoker" {
  project = var.project_id
  role    = "roles/run.invoker"
  member  = "serviceAccount:${google_service_account.drive_sync_sa.email}"
}

# Optional: Cloud Functions invoker (compat)
resource "google_project_iam_member" "sa_cf_invoker" {
  project = var.project_id
  role    = "roles/cloudfunctions.invoker"
  member  = "serviceAccount:${google_service_account.drive_sync_sa.email}"
}

