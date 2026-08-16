# Alert policies (spec: monitoring section). Notification email via var.
# Budget alerts live at billing-account level and are created once by hand
# (Terraform needs billing.budgets permissions the CI SA should not hold).

variable "alert_email" {
  type    = string
  default = ""
}

resource "google_monitoring_notification_channel" "email" {
  count        = var.alert_email == "" ? 0 : 1
  display_name = "veritas-alerts"
  type         = "email"
  labels = { email_address = var.alert_email }
}

locals {
  channels = var.alert_email == "" ? [] : [google_monitoring_notification_channel.email[0].id]
}

resource "google_monitoring_alert_policy" "face_errors" {
  display_name          = "face-errors: veritas-face 5xx > 2% (5m)"
  combiner              = "OR"
  notification_channels = local.channels
  conditions {
    display_name = "5xx ratio"
    condition_monitoring_query_language {
      duration = "300s"
      query    = <<-EOT
        fetch cloud_run_revision
        | filter resource.service_name == 'veritas-face'
        | metric 'run.googleapis.com/request_count'
        | align rate(1m)
        | group_by [metric.response_code_class],
            [value_request_count_aggregate: aggregate(value.request_count)]
        | { filter metric.response_code_class == '5xx'; ident }
        | ratio | condition val() > 0.02 '1'
      EOT
    }
  }
}

resource "google_monitoring_alert_policy" "journey_latency" {
  display_name          = "journey-latency: api p95 > 8s (15m)"
  combiner              = "OR"
  notification_channels = local.channels
  conditions {
    display_name = "p95 request latency"
    condition_threshold {
      filter          = "resource.type = \"cloud_run_revision\" AND resource.labels.service_name = \"veritas-api\" AND metric.type = \"run.googleapis.com/request_latencies\""
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_PERCENTILE_95"
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 8000
      duration        = "900s"
    }
  }
}

resource "google_monitoring_alert_policy" "docai_failures" {
  display_name          = "docai-failures: Document AI error rate (10m)"
  combiner              = "OR"
  notification_channels = local.channels
  conditions {
    display_name = "non-OK Document AI responses"
    condition_threshold {
      filter          = "resource.type = \"consumed_api\" AND resource.labels.service = \"documentai.googleapis.com\" AND metric.type = \"serviceruntime.googleapis.com/api/request_count\" AND metric.labels.response_code_class != \"2xx\""
      aggregations {
        alignment_period   = "600s"
        per_series_aligner = "ALIGN_SUM"
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 20
      duration        = "600s"
    }
  }
}

# fallback-spike (tier-rate) alerting reads the usage counters in Firestore;
# it ships with the dashboard insights rather than as an infra metric.
# Budget alerts: billing-account level, created once by hand (see deploy.sh).

resource "google_monitoring_alert_policy" "webhook_dlq" {
  display_name          = "webhook-dlq: task attempts exhausted"
  combiner              = "OR"
  notification_channels = local.channels
  conditions {
    display_name = "max-attempts task failures"
    condition_threshold {
      filter          = "resource.type = \"cloud_tasks_queue\" AND resource.labels.queue_id = \"veritas-webhooks\" AND metric.type = \"cloudtasks.googleapis.com/queue/task_attempt_count\" AND metric.labels.response_code != \"OK\""
      aggregations {
        alignment_period   = "600s"
        per_series_aligner = "ALIGN_SUM"
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 50
      duration        = "600s"
    }
  }
}
