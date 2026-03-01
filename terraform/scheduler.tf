resource "google_cloud_scheduler_job" "drive_sync_schedule" {
  name        = "drive-sync-schedule"
  description = "Invoke drive sync HTTP function on a schedule"
  schedule    = var.schedule_cron
  time_zone   = "Asia/Tokyo"
  region      = var.region

  http_target {
    http_method = "POST"
    uri         = google_cloudfunctions2_function.drive_sync.service_config[0].uri

    oidc_token {
      service_account_email = google_service_account.drive_sync_sa.email
      audience              = google_cloudfunctions2_function.drive_sync.service_config[0].uri
    }
  }

  depends_on = [
    google_cloudfunctions2_function.drive_sync,
  ]
}
