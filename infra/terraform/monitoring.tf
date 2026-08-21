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

# watchlist freshness (G5.1). No GCP-native metric knows how old our copy of
# OFAC/UN/EU is, so the daily refresh logs one structured line per list and the
# metric below extracts the age from it. A gauge rather than a "did it run"
# counter: Cloud Monitoring caps an alignment period and a retest window at
# roughly 24h, so a 48h staleness rule cannot be expressed as a 48h window —
# but it is trivially expressed as "the age the job itself reported went over
# 48". The absence condition covers the other failure: the refresh not running
# at all, which emits no line and would otherwise leave the gauge silent.
resource "google_logging_metric" "watchlist_age" {
  name   = "veritas/watchlist_age_hours"
  filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"veritas-api\" AND jsonPayload.event=\"watchlist_freshness\""
  metric_descriptor {
    metric_kind = "GAUGE"
    value_type  = "DOUBLE"
    unit        = "h"
    labels {
      key         = "list"
      value_type  = "STRING"
      description = "ofac | un | eu"
    }
  }
  value_extractor  = "EXTRACT(jsonPayload.age_hours)"
  label_extractors = { "list" = "EXTRACT(jsonPayload.list)" }
}

resource "google_monitoring_alert_policy" "watchlist_staleness" {
  display_name          = "watchlist-staleness: a sanctions list is older than 48h"
  combiner              = "OR"
  notification_channels = local.channels
  conditions {
    display_name = "list age over 48h"
    condition_threshold {
      filter = "metric.type = \"logging.googleapis.com/user/veritas/watchlist_age_hours\" AND resource.type = \"cloud_run_revision\""
      aggregations {
        alignment_period     = "3600s"
        per_series_aligner   = "ALIGN_MAX"
        cross_series_reducer = "REDUCE_MAX"
        group_by_fields      = ["metric.label.list"]
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 48
      duration        = "3600s"
    }
  }
  conditions {
    display_name = "refresh stopped reporting"
    condition_absent {
      filter = "metric.type = \"logging.googleapis.com/user/veritas/watchlist_age_hours\" AND resource.type = \"cloud_run_revision\""
      aggregations {
        alignment_period   = "3600s"
        per_series_aligner = "ALIGN_MAX"
      }
      duration = "86400s"
    }
  }
}

# status-list availability (G6.T3). The published revocation list is the only
# way an outside verifier learns a credential was revoked, and the policy we
# publish tells them to fall back on a cached copy for up to 24h and then
# refuse. That promise is only honest if we know when the endpoint is down, so
# this is measured from outside rather than from our own request log: an
# uptime check reaches the same URL a verifier does, and catches the failures a
# 5xx counter cannot see because the request never arrived.
#
# Pointed at the Cloud Run host rather than the hosting origin: the rewrite is
# one more thing that can break, and an alert that goes quiet when its own
# probe path breaks is worse than none. The list is public and unauthenticated,
# so the probe needs no credential.
resource "google_monitoring_uptime_check_config" "status_list" {
  display_name = "status-list"
  timeout      = "10s"
  period       = "300s"
  http_check {
    path         = "/v1/credentials/status/0"
    port         = 443
    use_ssl      = true
    validate_ssl = true
  }
  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project
      host       = trimprefix(google_cloud_run_v2_service.api.uri, "https://")
    }
  }
}

resource "google_monitoring_alert_policy" "status_list_down" {
  display_name          = "status-list-down: the published revocation list is unreachable (10m)"
  combiner              = "OR"
  notification_channels = local.channels
  conditions {
    display_name = "uptime checks failing"
    condition_threshold {
      filter = join(" AND ", [
        "metric.type = \"monitoring.googleapis.com/uptime_check/check_passed\"",
        "resource.type = \"uptime_url\"",
        "metric.label.check_id = \"${google_monitoring_uptime_check_config.status_list.uptime_check_id}\"",
      ])
      aggregations {
        # Fraction of probes that passed, across every probing region. A single
        # region failing is the internet, not an outage; the alert wants the
        # case where most of them cannot reach it.
        alignment_period     = "600s"
        per_series_aligner   = "ALIGN_FRACTION_TRUE"
        cross_series_reducer = "REDUCE_MEAN"
      }
      comparison      = "COMPARISON_LT"
      threshold_value = 0.5
      duration        = "600s"
      trigger { count = 1 }
    }
  }
}
