# Cloud Monitoring notification channels and alert policies

# Email notification channel
resource "google_monitoring_notification_channel" "email" {
  display_name = "Drive Sync Email Notifications"
  type         = "email"

  labels = {
    email_address = var.notification_email
  }

  enabled = true
}

# Drive Sync - Success notification
resource "google_monitoring_alert_policy" "drive_sync_success" {
  display_name = "Drive Sync - Sync Completed"
  combiner     = "OR"
  enabled      = true

  conditions {
    display_name = "Drive sync completed successfully"

    condition_matched_log {
      filter = <<-EOT
        resource.type="cloud_run_revision"
        resource.labels.service_name="drive-sync"
        textPayload=~"Drive sync completed"
      EOT
    }
  }

  notification_channels = [
    google_monitoring_notification_channel.email.name
  ]

  alert_strategy {
    notification_rate_limit {
      period = "300s"
    }
  }

  documentation {
    content = <<-EOT
# Drive Sync Completed

The Drive Sync function has successfully completed a sync operation.

## Details
This notification is sent once per scheduled execution.

## Next Steps
- Check Cloud Logging for detailed sync information
- Verify files in the archive bucket: gs://${var.archive_bucket_name}

## View Logs
\`\`\`bash
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="drive-sync" AND textPayload=~"Drive sync completed"' --limit=10
\`\`\`
    EOT
    mime_type = "text/markdown"
  }
}

# Drive Sync - Error notification
resource "google_monitoring_alert_policy" "drive_sync_error" {
  display_name = "Drive Sync - Error Alert"
  combiner     = "OR"
  enabled      = true

  conditions {
    display_name = "Drive Sync encountered an error"

    condition_matched_log {
      filter = <<-EOT
        resource.type="cloud_run_revision"
        resource.labels.service_name="drive-sync"
        severity>=ERROR
      EOT
    }
  }

  notification_channels = [
    google_monitoring_notification_channel.email.name
  ]

  alert_strategy {
    notification_rate_limit {
      period = "300s"
    }
  }

  documentation {
    content = <<-EOT
# Drive Sync Error Alert

The Drive Sync function encountered an error during execution.

## Troubleshooting Steps
1. Check Cloud Logging for detailed error messages
2. Verify Drive folder permissions
3. Check service account permissions
4. Verify DRIVE_FOLDER_ID environment variable

## View Error Logs
\`\`\`bash
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="drive-sync" AND severity>=ERROR' --limit=20
\`\`\`

## Common Issues
- Drive folder not shared with service account: drive-sync-sa@PROJECT_ID.iam.gserviceaccount.com
- Network timeout during large file downloads
- Insufficient GCS bucket permissions
    EOT
    mime_type = "text/markdown"
  }
}
