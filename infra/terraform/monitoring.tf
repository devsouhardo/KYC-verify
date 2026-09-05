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
  labels       = { email_address = var.alert_email }
}

locals {
  channels = var.alert_email == "" ? [] : [google_monitoring_notification_channel.email[0].id]
  # Every alert names its runbook (G12.3): the policy is the pager, the anchor
  # in docs/index.html#monitoring is what to do about it. infra/check-runbooks.py
  # fails the infra gate when a policy has no link or the anchor does not exist.
  runbook = "https://pp.tuiber.com/veritas#rb-"
}

resource "google_monitoring_alert_policy" "face_errors" {
  display_name          = "face-errors: veritas-face 5xx > 2% (5m)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}face-errors"
    mime_type = "text/markdown"
  }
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
  documentation {
    content   = "Runbook: ${local.runbook}journey-latency"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "p95 request latency"
    condition_threshold {
      filter = "resource.type = \"cloud_run_revision\" AND resource.labels.service_name = \"veritas-api\" AND metric.type = \"run.googleapis.com/request_latencies\""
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
  documentation {
    content   = "Runbook: ${local.runbook}docai-failures"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "non-OK Document AI responses"
    condition_threshold {
      filter = "resource.type = \"consumed_api\" AND resource.labels.service = \"documentai.googleapis.com\" AND metric.type = \"serviceruntime.googleapis.com/api/request_count\" AND metric.labels.response_code_class != \"2xx\""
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
  documentation {
    content   = "Runbook: ${local.runbook}webhook-dlq"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "max-attempts task failures"
    condition_threshold {
      filter = "resource.type = \"cloud_tasks_queue\" AND resource.labels.queue_id = \"veritas-webhooks\" AND metric.type = \"cloudtasks.googleapis.com/queue/task_attempt_count\" AND metric.labels.response_code != \"OK\""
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
    metric_kind = "DELTA"
    value_type  = "DISTRIBUTION"
    unit        = "h"
    labels {
      key         = "list"
      value_type  = "STRING"
      description = "ofac | un | eu"
    }
  }
  # A distribution, not a gauge, because that is the only logs-based shape a
  # value can be extracted into. The job reports one point per list per run, so
  # the distribution in any hour holds that run's age and the p99 below reads
  # back as "the age the job last reported".
  value_extractor = "EXTRACT(jsonPayload.age_hours)"
  bucket_options {
    exponential_buckets {
      num_finite_buckets = 24
      growth_factor      = 1.4
      scale              = 1
    }
  }
  label_extractors = { "list" = "EXTRACT(jsonPayload.list)" }
}

# Monitoring resolves a logs-based metric type from its own catalogue, which the
# Logging API populates asynchronously — an alert policy created in the same
# apply as the metric it watches gets a 404 telling you to try again in ten
# minutes. Waiting once, at creation, is the difference between a first deploy
# that works and one that fails and needs a human to notice and retrigger it.
# Already-created state means no wait on any later apply.
resource "time_sleep" "logs_metrics_propagate" {
  depends_on = [
    google_logging_metric.watchlist_age, google_logging_metric.vc_volume,
    google_logging_metric.usage_report_warnings, google_logging_metric.rate_limit_fail_open,
    google_logging_metric.security_events,
  ]
  create_duration = "10m"
}

resource "google_monitoring_alert_policy" "watchlist_staleness" {
  depends_on            = [time_sleep.logs_metrics_propagate]
  display_name          = "watchlist-staleness: a sanctions list is older than 48h"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}watchlist-staleness"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "list age over 48h"
    condition_threshold {
      filter = "metric.type = \"logging.googleapis.com/user/veritas/watchlist_age_hours\" AND resource.type = \"cloud_run_revision\""
      aggregations {
        alignment_period     = "3600s"
        per_series_aligner   = "ALIGN_PERCENTILE_99"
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
        per_series_aligner = "ALIGN_PERCENTILE_99"
      }
      # 23h30m is the API ceiling on an absence window; a day of silence from a
      # daily job is the signal either way.
      duration = "84600s"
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
  documentation {
    content   = "Runbook: ${local.runbook}status-list-down"
    mime_type = "text/markdown"
  }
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

# credential volume (G6.T4). A stolen issuer key mints credentials
# indistinguishable from ours, so nothing about a single credential gives a
# compromise away — only volume does. There is no GCP-native metric for either
# signal and the `usage` counters are monthly and tenant-scoped, so the API
# logs one structured line per lifecycle event and the counter below extracts
# them, exactly as watchlist freshness does above.
#
# Sandbox is filtered out at the metric rather than at the alert: test traffic
# issues and revokes on its own rhythm and would drown both signals.
resource "google_logging_metric" "vc_volume" {
  name   = "veritas/vc_volume"
  filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"veritas-api\" AND jsonPayload.event=\"vc_volume\" AND jsonPayload.live=true"
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    labels {
      key         = "vc_event"
      value_type  = "STRING"
      description = "approved | issued | revoked"
    }
  }
  label_extractors = { "vc_event" = "EXTRACT(jsonPayload.vc_event)" }
}

# The tell is specific: every credential comes from an approval, so issuance
# can never legitimately outrun approvals over an hour. A difference rather
# than a ratio, because the case worth catching hardest is credentials minted
# with no approvals at all behind them — a ratio has no value to compare when
# its denominator is zero, which is exactly then. The small threshold absorbs
# the boundary case where an approval lands in one hour and its credential in
# the next.
resource "google_monitoring_alert_policy" "credential_divergence" {
  depends_on            = [time_sleep.logs_metrics_propagate]
  display_name          = "credential-divergence: credentials issued outrunning approvals (1h)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}credential-divergence"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "issued minus approved"
    condition_monitoring_query_language {
      duration = "3600s"
      query    = <<-EOT
        fetch cloud_run_revision
        | metric 'logging.googleapis.com/user/veritas/vc_volume'
        | align delta(1h)
        | group_by [metric.vc_event], [v: aggregate(value.vc_volume)]
        | { filter metric.vc_event == 'issued' | group_by [], [issued: aggregate(v)]
          ; filter metric.vc_event == 'approved' | group_by [], [approved: aggregate(v)] }
        | outer_join 0, 0
        | value [diff: val(0) - val(1)]
        | condition diff > 5
      EOT
    }
  }
}

# The other shape a compromise takes: somebody who should not be able to
# revoking en masse. A flat ceiling rather than a comparison, because there is
# nothing revocation should track — a normal hour has a handful, driven by
# holders deleting their own check.
resource "google_monitoring_alert_policy" "credential_revocation_rate" {
  depends_on            = [time_sleep.logs_metrics_propagate]
  display_name          = "credential-revocation-rate: revocations well above normal (1h)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}credential-revocation-rate"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "revocations per hour"
    condition_threshold {
      filter = join(" AND ", [
        "metric.type = \"logging.googleapis.com/user/veritas/vc_volume\"",
        "resource.type = \"cloud_run_revision\"",
        "metric.labels.vc_event = \"revoked\"",
      ])
      aggregations {
        alignment_period   = "3600s"
        per_series_aligner = "ALIGN_SUM"
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 25
      duration        = "3600s"
    }
  }
}

# --- G12.3: the subsystems that had no alert ---------------------------------

# The API's own error rate, the mirror of face-errors: the journey and the
# customer API both live here, so 5xx from this service is applicants stuck
# and integrators failing at once.
resource "google_monitoring_alert_policy" "api_errors" {
  display_name          = "api-errors: veritas-api 5xx > 2% (5m)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}api-errors"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "5xx ratio"
    condition_monitoring_query_language {
      duration = "300s"
      query    = <<-EOT
        fetch cloud_run_revision
        | filter resource.service_name == 'veritas-api'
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

# S8 processing is the one latency number docs/pipeline.html says to defend
# (6 s p95 on CPU); it is dominated by this service, and it is the alert the
# GPU decision hangs off.
resource "google_monitoring_alert_policy" "face_latency" {
  display_name          = "face-latency: veritas-face p95 > 6s (15m)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}face-latency"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "p95 request latency"
    condition_threshold {
      filter = "resource.type = \"cloud_run_revision\" AND resource.labels.service_name = \"veritas-face\" AND metric.type = \"run.googleapis.com/request_latencies\""
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_PERCENTILE_95"
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 6000
      duration        = "900s"
    }
  }
}

# Every cron job in main.tf is a Cloud Scheduler job named veritas-*, and a
# failed attempt is the only signal any of them gives: the expire sweep, the
# retention sweep, the watchlist refresh, the usage report, the sandbox purge,
# the GeoIP and analytics refreshes. One policy, grouped by job, rather than
# seven — a new job is covered the day it is added.
resource "google_monitoring_alert_policy" "cron_failures" {
  display_name          = "cron-failures: a veritas-* scheduler job failed (10m)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}cron-failures"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "non-OK attempts"
    condition_threshold {
      filter = join(" AND ", [
        "resource.type = \"cloud_scheduler_job\"",
        "resource.labels.job_id = starts_with(\"veritas-\")",
        "metric.type = \"cloudscheduler.googleapis.com/job/attempt_count\"",
        "metric.labels.status != \"OK\"",
      ])
      aggregations {
        alignment_period     = "600s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
        group_by_fields      = ["resource.label.job_id"]
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"
      trigger { count = 1 }
    }
  }
}

# Stripe reporting drift (G7.2). The daily usage report logs one warning per
# tenant/metric it could not push or reconcile (billing/metering.py); nothing
# else records that a tenant's invoice is now short. Counted as the watchlist
# and VC metrics are, alerted daily: the job runs once a day, so one warning
# is one tenant under-billed until someone looks.
resource "google_logging_metric" "usage_report_warnings" {
  name   = "veritas/usage_report_warnings"
  filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"veritas-api\" AND textPayload:\"usage report:\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }
}

resource "google_monitoring_alert_policy" "usage_report_drift" {
  depends_on            = [time_sleep.logs_metrics_propagate]
  display_name          = "usage-report-drift: the daily Stripe usage report could not push or reconcile (24h)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}usage-report-drift"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "report warnings in the last day"
    condition_threshold {
      filter = "metric.type = \"logging.googleapis.com/user/veritas/usage_report_warnings\" AND resource.type = \"cloud_run_revision\""
      aggregations {
        alignment_period   = "3600s"
        per_series_aligner = "ALIGN_SUM"
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"
      trigger { count = 1 }
    }
  }
}

# Rate-limit fail-open (app/middleware.py). When the shared store cannot
# answer, the cross-instance sustained gate lets the request through rather
# than turning a store blip into an outage — by design. A handful an hour is
# the store hiccuping; a burst means the shared gate is effectively off while
# the per-instance bucket alone stands between an abuser and the API.
resource "google_logging_metric" "rate_limit_fail_open" {
  name   = "veritas/rate_limit_fail_open"
  filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"veritas-api\" AND jsonPayload.event=\"rate_limit_fail_open\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }
}

resource "google_monitoring_alert_policy" "rate_limit_fail_open" {
  depends_on            = [time_sleep.logs_metrics_propagate]
  display_name          = "rate-limit-fail-open: the shared rate gate is failing open (10m)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}rate-limit-fail-open"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "fail-open events"
    condition_threshold {
      filter = "metric.type = \"logging.googleapis.com/user/veritas/rate_limit_fail_open\" AND resource.type = \"cloud_run_revision\""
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

# The security event log (G12.4b, threat model A-4): every line
# app.auth.security_event prints — failed API-key and dashboard auth, key
# creation and revocation, webhook config changes, threshold changes, evidence
# URL issuance, erasures — counted by kind. The alert watches the two failure
# kinds only: the rest are audit, read on demand, not paged on.
resource "google_logging_metric" "security_events" {
  name   = "veritas/security_events"
  filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"veritas-api\" AND jsonPayload.event=\"security\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    labels {
      key         = "kind"
      value_type  = "STRING"
      description = "api_key_auth_failed | dashboard_auth_failed | key_created | key_revoked | webhook_config_changed | thresholds_changed | evidence_url_issued | erasure"
    }
  }
  label_extractors = { "kind" = "EXTRACT(jsonPayload.kind)" }
}

resource "google_monitoring_alert_policy" "auth_failures" {
  depends_on            = [time_sleep.logs_metrics_propagate]
  display_name          = "auth-failures: API-key or dashboard auth failing far above normal (10m)"
  combiner              = "OR"
  notification_channels = local.channels
  documentation {
    content   = "Runbook: ${local.runbook}auth-failures"
    mime_type = "text/markdown"
  }
  conditions {
    display_name = "auth failures"
    condition_threshold {
      filter = join(" AND ", [
        "metric.type = \"logging.googleapis.com/user/veritas/security_events\"",
        "resource.type = \"cloud_run_revision\"",
        "metric.labels.kind = one_of(\"api_key_auth_failed\", \"dashboard_auth_failed\")",
      ])
      aggregations {
        alignment_period     = "600s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 100
      duration        = "600s"
    }
  }
}
