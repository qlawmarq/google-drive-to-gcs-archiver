locals {
  source_bucket_name  = var.create_source_bucket ? google_storage_bucket.source[0].name : var.source_bucket_name
}

resource "google_cloudfunctions2_function" "drive_sync" {
  name        = "drive-sync"
  location    = var.region
  description = "Syncs Google Drive folder to GCS preserving folder structure"

  build_config {
    runtime     = "python311"
    entry_point = "drive_sync"
    source {
      storage_source {
        bucket = local.source_bucket_name
        object = var.drive_sync_zip_object
      }
    }
  }

  service_config {
    available_memory        = "512M"
    timeout_seconds         = 540
    ingress_settings        = "ALLOW_INTERNAL_ONLY"
    service_account_email   = google_service_account.drive_sync_sa.email
    environment_variables = {
      BUCKET_NAME       = google_storage_bucket.archive.name
      DRIVE_FOLDER_ID   = var.drive_folder_id
      MAX_FILES_PER_RUN = "500"
      TIMEOUT_SECONDS   = "480"
      LOG_LEVEL         = "INFO"
      RELEASE_VERSION   = var.release_version
    }
  }

  labels = {
    component = "drive-sync"
  }

  depends_on = [
    google_project_service.run,
    google_project_service.cloudbuild,
    google_project_service.artifactregistry,
    google_project_service.drive,
  ]
}
