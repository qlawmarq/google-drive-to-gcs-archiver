output "archive_bucket" {
  value = google_storage_bucket.archive.name
}

output "source_bucket" {
  value = var.create_source_bucket ? google_storage_bucket.source[0].name : var.source_bucket_name
}

output "drive_sync_url" {
  description = "HTTP URL for drive sync function"
  value       = google_cloudfunctions2_function.drive_sync.service_config[0].uri
}
