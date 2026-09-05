# Veritas serverless — all GCP resources. Flat by design (ponytail: modules
# when a second consumer exists). One file per concern would also work; kept
# together while the resource count is small.

terraform {
  required_version = ">= 1.7"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 6.0" }
    time   = { source = "hashicorp/time", version = "~> 0.12" }
  }
  backend "gcs" {} # bucket via -backend-config, see README
}

provider "google" {
  project = var.project
  region  = var.region
}

# ---------- APIs ----------
resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com", "documentai.googleapis.com",
    "storage.googleapis.com", "cloudtasks.googleapis.com", "cloudscheduler.googleapis.com",
    "secretmanager.googleapis.com", "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com", "identitytoolkit.googleapis.com",
    "aiplatform.googleapis.com", "sqladmin.googleapis.com",
    "certificatemanager.googleapis.com", "compute.googleapis.com", # G10.4 tenant custom domains
  ])
  service            = each.key
  disable_on_destroy = false
}

# ---------- Service accounts ----------
resource "google_service_account" "api" {
  account_id   = "sa-veritas-api"
  display_name = "veritas-api runtime"
}

resource "google_service_account" "face" {
  account_id   = "sa-veritas-face"
  display_name = "veritas-face runtime"
}

resource "google_service_account" "scheduler" {
  account_id   = "sa-veritas-scheduler"
  display_name = "Cloud Scheduler cron caller"
}

resource "google_project_iam_member" "api_roles" {
  for_each = toset([
    "roles/documentai.apiUser",
    "roles/cloudtasks.enqueuer",
    "roles/secretmanager.secretAccessor",
    "roles/aiplatform.user",
    "roles/iam.serviceAccountTokenCreator", # self-sign for V4 signed URLs
  ])
  project = var.project
  role    = each.key
  member  = "serviceAccount:${google_service_account.api.email}"
}

# ---------- Buckets ----------
resource "google_storage_bucket" "uploads" {
  name                        = "${var.project}-veritas-uploads"
  location                    = var.region
  uniform_bucket_level_access = true
  lifecycle_rule {
    condition { age = 30 } # data-protection doc: raw uploads 30d, non-negotiable
    action { type = "Delete" }
  }
  cors {
    origin = [var.verify_origin]
    method = ["PUT"]
    # responseHeader doubles as the request-header allowlist in GCS CORS; the
    # PUT carries the V4-signed x-goog-content-length-range header.
    response_header = ["Content-Type", "x-goog-content-length-range"]
    max_age_seconds = 3600
  }
}

resource "google_storage_bucket" "evidence" {
  name                        = "${var.project}-veritas-evidence"
  location                    = var.region
  uniform_bucket_level_access = true
  soft_delete_policy {
    retention_duration_seconds = 604800 # 7d: audit evidence survives bad deploys
  }
}

# Reference data only — the G3.2 geoip table and ASN sets, rebuilt weekly by
# /internal/cron/geoip-refresh. Deliberately not the evidence bucket: no
# applicant bytes live here, so no retention rule should ever reach it.
resource "google_storage_bucket" "assets" {
  name                        = "${var.project}-veritas-assets"
  location                    = var.region
  uniform_bucket_level_access = true
}

resource "google_storage_bucket_iam_member" "bucket_access" {
  for_each = {
    api_uploads   = { bucket = google_storage_bucket.uploads.name, sa = google_service_account.api.email }
    api_evidence  = { bucket = google_storage_bucket.evidence.name, sa = google_service_account.api.email }
    api_assets    = { bucket = google_storage_bucket.assets.name, sa = google_service_account.api.email }
    face_uploads  = { bucket = google_storage_bucket.uploads.name, sa = google_service_account.face.email }
    face_evidence = { bucket = google_storage_bucket.evidence.name, sa = google_service_account.face.email }
  }
  bucket = each.value.bucket
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${each.value.sa}"
}

# ---------- Firestore (decommissioned, G0.10) ----------
# The database is ABANDONED, not destroyed: terraform stops managing it but
# the data survives as the manual rollback of last resort. Physical deletion
# is a deliberate console/gcloud action once the team is done with it; this
# block goes away entirely in the commit after this policy has applied.
resource "google_firestore_database" "db" {
  name                              = "(default)"
  location_id                       = var.region
  type                              = "FIRESTORE_NATIVE"
  point_in_time_recovery_enablement = "POINT_IN_TIME_RECOVERY_ENABLED"
  deletion_policy                   = "ABANDON"
}

# ---------- Cloud SQL (G0: PostgreSQL replaces Firestore) ----------
# Access model: the Cloud SQL Python Connector with IAM auth (issue #19's
# preferred option) — mTLS + IAM authorization end to end, no VPC / private
# services access needed (this stack deliberately avoids a VPC, see the face
# ingress note). No password auth, no authorized networks, and
# connector_enforcement blocks any direct ip connection path.
resource "google_sql_database_instance" "pg" {
  name                = "veritas-pg"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = true
  depends_on          = [google_project_service.apis] # sqladmin.googleapis.com must be enabled first — no implicit ref, so this apply raced it

  settings {
    edition               = "ENTERPRISE"
    tier                  = "db-f1-micro" # smallest that fits; scale later (issue #19)
    connector_enforcement = "REQUIRED"

    ip_configuration {
      ipv4_enabled = true # reachable only through the connector; no authorized networks
      ssl_mode     = "ENCRYPTED_ONLY"
    }

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7
      backup_retention_settings {
        retained_backups = 7
      }
    }

    database_flags {
      name  = "cloudsql.iam_authentication"
      value = "on"
    }
  }
}

resource "google_sql_database" "veritas" {
  name     = "veritas"
  instance = google_sql_database_instance.pg.name
}

# IAM database user for the api runtime SA (username = email sans the
# .gserviceaccount.com suffix, per Cloud SQL IAM-auth convention).
resource "google_sql_user" "api" {
  name     = trimsuffix(google_service_account.api.email, ".gserviceaccount.com")
  instance = google_sql_database_instance.pg.name
  type     = "CLOUD_IAM_SERVICE_ACCOUNT"
}

resource "google_project_iam_member" "api_cloudsql" {
  for_each = toset([
    "roles/cloudsql.client",       # connect through the connector
    "roles/cloudsql.instanceUser", # IAM database authentication
  ])
  project = var.project
  role    = each.key
  member  = "serviceAccount:${google_service_account.api.email}"
}

# ---------- Document AI ----------
resource "google_document_ai_processor" "ocr" {
  location     = var.docai_location
  display_name = "veritas-ocr"
  type         = "OCR_PROCESSOR"
}

# Identity processors need one-time type enablement in the console; flip the
# var after that and their ids flow into the api env via outputs.
variable "enable_identity_processors" {
  type    = bool
  default = false
}

resource "google_document_ai_processor" "passport" {
  count        = var.enable_identity_processors ? 1 : 0
  location     = var.docai_location
  display_name = "veritas-passport"
  type         = "US_PASSPORT_PROCESSOR"
}

resource "google_document_ai_processor" "dl" {
  count        = var.enable_identity_processors ? 1 : 0
  location     = var.docai_location
  display_name = "veritas-dl"
  type         = "US_DRIVER_LICENSE_PROCESSOR"
}

# ---------- Artifact Registry ----------
resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = "veritas"
  format        = "DOCKER"
  # Every merge pushes ~3 GB of face image; without cleanup the repo grows
  # forever. Keep the 5 newest versions per package — enough to roll back.
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 5
    }
  }
  cleanup_policies {
    id     = "delete-stale"
    action = "DELETE"
    condition {
      older_than = "2592000s" # 30d — only versions outside keep-recent
    }
  }
}

# ---------- Cloud Run ----------
locals {
  image_api  = "${var.region}-docker.pkg.dev/${var.project}/veritas/api:${var.image_tag}"
  image_face = "${var.region}-docker.pkg.dev/${var.project}/veritas/face:${var.image_tag}"
}

resource "google_cloud_run_v2_service" "api" {
  name     = "veritas-api"
  location = var.region
  template {
    service_account = google_service_account.api.email
    scaling {
      min_instance_count = var.api_min_instances
      max_instance_count = 20
    }
    containers {
      image = local.image_api
      resources {
        limits = { cpu = "1", memory = "512Mi" }
        # Request-based billing: CPU billed only while serving. Without this
        # (cpu-throttling=false) every instance billed full CPU through its
        # ~15-min idle keep-warm — idle cost dwarfed the actual serving cost.
        cpu_idle          = true
        startup_cpu_boost = true
      }
      env {
        name  = "GCP_PROJECT"
        value = var.project
      }
      env {
        name  = "UPLOADS_BUCKET"
        value = google_storage_bucket.uploads.name
      }
      env {
        name  = "EVIDENCE_BUCKET"
        value = google_storage_bucket.evidence.name
      }
      env {
        name  = "ASSETS_BUCKET"
        value = google_storage_bucket.assets.name
      }
      env {
        name  = "FACE_SERVICE_URL"
        value = google_cloud_run_v2_service.face.uri
      }
      env {
        name  = "VERIFY_BASE_URL"
        value = var.verify_origin
      }
      env {
        name  = "NOTIFICATION_QUEUE"
        value = google_cloud_tasks_queue.notifications.id
      }
      env {
        name  = "NOTIFICATION_FROM_EMAIL"
        value = var.notification_from_email
      }
      env {
        name = "SENDGRID_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.sendgrid.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "STRIPE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.stripe_api_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "STRIPE_WEBHOOK_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.stripe_webhook_secret.secret_id
            version = "latest"
          }
        }
      }
      env {
        # Global cost gate. Tenants also opt in independently in /d/settings.
        name  = "TWILIO_ENABLED"
        value = var.twilio_enabled ? "1" : "0"
      }
      dynamic "env" {
        for_each = var.twilio_enabled ? {
          TWILIO_ACCOUNT_SID = var.twilio_account_sid
          TWILIO_FROM_NUMBER = var.twilio_from_number
        } : {}
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = var.twilio_enabled ? { TWILIO_AUTH_TOKEN = true } : {}
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.twilio_auth_token.secret_id
              version = "latest"
            }
          }
        }
      }
      env {
        # Without this the API defaults to the stub extractor and live sessions
        # get canned fields — the ladder never reaches the processor below.
        name  = "OCR_PROVIDER"
        value = "docai"
      }
      env {
        # Tier 2 of the ladder; without it non-MRZ documents (both NID types)
        # have no extraction path while the identity processors stay flagged off.
        name  = "GEMINI_MODEL"
        value = "gemini-2.5-flash"
      }
      env {
        name  = "DOCAI_LOCATION"
        value = var.docai_location
      }
      env {
        name  = "DOCAI_PROCESSOR_OCR"
        value = google_document_ai_processor.ocr.id
      }
      env {
        name = "API_KEY_PEPPER"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.pepper.secret_id
            version = "latest"
          }
        }
      }
      env {
        # Signs the audit-ready verification reports (G4.3). Absent, the API
        # refuses to sign rather than falling back to the development key.
        name = "REPORT_SIGNING_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.report_signing_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        # Signs credentials, presentations and the published status list
        # (G6.T6). Its own key, not the report key: see the secret above.
        name = "CREDENTIAL_SIGNING_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.credential_signing_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        # Public halves did.json publishes beside the active key (G6.2): the
        # incoming key before it signs, the outgoing key until the last
        # credential it signed expires. Also how the report key stays resolvable
        # for the credentials it signed before G6.T6 split them. Empty outside a
        # rotation — the runbook is in docs/credentials.html. Public keys, so
        # plain env, not a secret.
        name  = "VC_PUBLISHED_KEYS"
        value = var.vc_published_keys
      }
      # G0.8 store flip: present only when var.sql_store=true. Rollback is the
      # same lever back (Firestore data stays untouched — see the cutover
      # runbook, scripts/RUNBOOK-g0-cutover.md).
      dynamic "env" {
        for_each = var.sql_store ? {
          VERITAS_SQL_INSTANCE = google_sql_database_instance.pg.connection_name
          VERITAS_SQL_DB       = google_sql_database.veritas.name
          VERITAS_SQL_USER     = google_sql_user.api.name
        } : {}
        content {
          name  = env.key
          value = env.value
        }
      }
    }
    max_instance_request_concurrency = 80
    # /j/face waits synchronously on the face service scoring a 20+-frame
    # burst; a cold face instance takes 60-90s. Must outlast the face client
    # timeout (280s) or Cloud Run kills the request mid-scoring and the
    # applicant is stuck retrying forever.
    timeout = "300s"
  }
}

resource "google_cloud_run_v2_service" "face" {
  name     = "veritas-face"
  location = var.region
  # IAM is the auth boundary (run.invoker → api SA only, OIDC-verified at the
  # front door). Internal-only ingress 404s Cloud Run→Cloud Run calls unless
  # the api routes egress through a VPC — which this stack deliberately avoids.
  ingress = "INGRESS_TRAFFIC_ALL"
  template {
    service_account = google_service_account.face.email
    scaling {
      min_instance_count = 0
      max_instance_count = 10
    }
    containers {
      image = local.image_face
      resources {
        limits = { cpu = "4", memory = "4Gi" }
        # Request-based billing (see api). At 4 vCPU the idle keep-warm was
        # the single biggest cost line: ~$0.09 per idle window vs ~$0.001 of
        # actual scoring compute per verification.
        cpu_idle          = true
        startup_cpu_boost = true
      }
      env {
        name  = "GCP_PROJECT"
        value = var.project
      }
      env {
        name  = "UPLOADS_BUCKET"
        value = google_storage_bucket.uploads.name
      }
      env {
        name  = "EVIDENCE_BUCKET"
        value = google_storage_bucket.evidence.name
      }
      startup_probe {
        http_get { path = "/health" }
        period_seconds    = 5
        failure_threshold = 24
      }
    }
    max_instance_request_concurrency = 4
    # Worst case: 3rd challenge attempt = 44 frames x (detect+PAD+embed) on a
    # cold CPU instance. 120s clipped real applicants mid-check.
    timeout = "300s"
  }
}

resource "google_cloud_run_v2_service_iam_member" "api_public" {
  name     = google_cloud_run_v2_service.api.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers" # behind Firebase Hosting rewrite; key/token auth in-app
}

resource "google_cloud_run_v2_service_iam_member" "face_from_api" {
  name     = google_cloud_run_v2_service.face.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.api.email}"
}

# ---------- Cloud Tasks (webhooks) ----------
resource "google_cloud_tasks_queue" "webhooks" {
  name     = "veritas-webhooks"
  location = var.region
  retry_config {
    max_attempts  = 7
    min_backoff   = "60s"
    max_backoff   = "86400s"
    max_doublings = 5
  }
}

resource "google_cloud_tasks_queue" "notifications" {
  name     = "veritas-notifications"
  location = var.region
  retry_config {
    max_attempts  = 7
    min_backoff   = "60s"
    max_backoff   = "86400s"
    max_doublings = 5
  }
}

# ---------- Cloud Scheduler ----------
resource "google_cloud_scheduler_job" "expire" {
  name     = "veritas-expire-sweep"
  schedule = "*/15 * * * *"
  http_target {
    uri         = "${google_cloud_run_v2_service.api.uri}/internal/cron/expire"
    http_method = "POST"
    oidc_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
}

resource "google_cloud_scheduler_job" "retention" {
  name     = "veritas-retention-sweep"
  schedule = "0 3 * * *"
  http_target {
    uri         = "${google_cloud_run_v2_service.api.uri}/internal/cron/retention"
    http_method = "POST"
    oidc_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
}

# Weekly is right for the ip2asn table: ASN reassignments move on a scale of
# weeks, and a rebuild is a ~4 MB fetch plus one bucket write.
resource "google_cloud_scheduler_job" "geoip_refresh" {
  name     = "veritas-geoip-refresh"
  schedule = "0 4 * * 1"
  http_target {
    uri         = "${google_cloud_run_v2_service.api.uri}/internal/cron/geoip-refresh"
    http_method = "POST"
    oidc_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
}

# Nightly, after the retention and sandbox sweeps have settled the day's rows.
# Daily rather than hourly because the job sends the month-to-date total each
# time: a missed night is corrected by the next one, not lost (G7.2).
resource "google_cloud_scheduler_job" "usage_report" {
  name     = "veritas-usage-report"
  schedule = "0 5 * * *"
  http_target {
    uri         = "${google_cloud_run_v2_service.api.uri}/internal/cron/report-usage"
    http_method = "POST"
    oidc_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
}

resource "google_cloud_scheduler_job" "purge_sandbox" {
  name     = "veritas-purge-sandbox"
  schedule = "30 3 * * *"
  http_target {
    uri         = "${google_cloud_run_v2_service.api.uri}/internal/cron/purge-sandbox"
    http_method = "POST"
    oidc_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
}

# Daily is the cadence the sources themselves publish at; the staleness alert
# in monitoring.tf allows two misses before it pages.
resource "google_cloud_scheduler_job" "watchlist_refresh" {
  name     = "veritas-watchlist-refresh"
  schedule = "0 2 * * *"
  # Three multi-megabyte downloads plus parsing do not fit the 180s default.
  # Cloud Run's own 300s request timeout stays the real ceiling; this only
  # stops Scheduler from calling it a failure while the work is still running.
  attempt_deadline = "600s"
  http_target {
    uri         = "${google_cloud_run_v2_service.api.uri}/internal/cron/watchlist-refresh"
    http_method = "POST"
    oidc_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
}

# Hourly, not nightly like its neighbours. The four materialized views behind
# /d/analytics/* are created WITH NO DATA inside the refresh itself
# (app/analytics.py) and exist nowhere else, so until this job's first run the
# Overview and Billing screens 500 on a fresh environment — a nightly cadence
# would leave that hole open for up to a day after every new deploy, and leave
# every dashboard a day behind the sessions it reports on.
resource "google_cloud_scheduler_job" "analytics_refresh" {
  name     = "veritas-analytics-refresh"
  schedule = "0 * * * *"
  # DDL for four views plus four full REFRESH passes in one transaction under an
  # advisory lock does not fit Scheduler's 180s default. 300s and no more: that
  # is the api service's own request timeout above, so a longer deadline would
  # only wait on a request Cloud Run has already killed.
  attempt_deadline = "300s"
  http_target {
    uri         = "${google_cloud_run_v2_service.api.uri}/internal/cron/analytics-refresh"
    http_method = "POST"
    oidc_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
}

resource "google_cloud_run_v2_service_iam_member" "scheduler_invokes_api" {
  name     = google_cloud_run_v2_service.api.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

# ---------- Secrets ----------
resource "google_secret_manager_secret" "pepper" {
  secret_id = "api-key-pepper"
  replication {
    auto {}
  }
  # Value set out-of-band: gcloud secrets versions add api-key-pepper --data-file=-
}

resource "google_secret_manager_secret" "sendgrid" {
  secret_id = "sendgrid-api-key"
  replication {
    auto {}
  }
  # Value set out-of-band: gcloud secrets versions add sendgrid-api-key --data-file=-
}

# Billing (G7.1). Two secrets, not one: the API key is our credential for
# calling Stripe, the endpoint secret is Stripe's credential for calling us, and
# a leak of either must not hand over the other direction.
#
# Both need a version before the apply that wires them, for the same reason the
# signing keys do: Cloud Run resolves a secret_key_ref when the revision starts,
# so a secret with no versions is a revision that never comes up — not a feature
# that is quietly off. An *empty* version is a valid answer for an environment
# without billing: the client then refuses to call and the webhook door answers
# 503, which is the switched-off behaviour, reached deliberately.
# scripts/deploy.sh step 3 creates both.
resource "google_secret_manager_secret" "stripe_api_key" {
  secret_id = "stripe-api-key"
  replication {
    auto {}
  }
  # Value set out-of-band: gcloud secrets versions add stripe-api-key --data-file=-
  # Use a restricted key, not the account's secret key.
}

resource "google_secret_manager_secret" "stripe_webhook_secret" {
  secret_id = "stripe-webhook-secret"
  replication {
    auto {}
  }
  # Value set out-of-band, from the endpoint's "Signing secret" (whsec_...) in
  # the Stripe dashboard, after pointing it at <api>/billing/stripe/webhook:
  #   gcloud secrets versions add stripe-webhook-secret --data-file=-
}

resource "google_secret_manager_secret" "twilio_auth_token" {
  secret_id = "twilio-auth-token"
  replication {
    auto {}
  }
  # Optional while var.twilio_enabled=false. Add a version before enabling.
}

# The report signing identity: Ed25519 seed (base64url, 32 raw bytes) behind the
# signed verification reports, and nothing else. Rotating it invalidates nothing
# already issued — old reports name their key id and the public half stays
# published at /v1/report-key.
# The break-glass `postgres` password from the G0.8 runbook, which is what
# migrations authenticate as. Not the API's credential — the API reaches the
# instance as its own IAM user over the connector, with no password anywhere —
# and deliberately still a password: alembic runs as the role that owns the
# tables, so that the grants the runbook set up keep applying to every table a
# later migration creates. Rotating it means `gcloud sql users set-password
# postgres` and a new version here, in that order.
resource "google_secret_manager_secret" "postgres_password" {
  secret_id = "postgres-password"
  replication {
    auto {}
  }
  # Value set out-of-band, matching what the instance was given.
}

resource "google_secret_manager_secret" "report_signing_key" {
  secret_id = "report-signing-key"
  replication {
    auto {}
  }
  # Value set out-of-band:
  #   python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='))" \
  #     | gcloud secrets versions add report-signing-key --data-file=-
}

# The credential signing identity, same shape, deliberately a different key
# (G6.T6). The two surfaces recover differently under compromise: an archived
# report has to stay checkable against the key that signed it, while every live
# credential has to stop working at once, and one key cannot be pulled two ways.
#
# A version has to exist before the first apply that wires it: Cloud Run will
# not start a revision whose secret_key_ref points at a secret with no
# versions. The one-off cutover order is in the credentials doc's runbook, and
# it also has to publish the report key while pre-split credentials are alive.
resource "google_secret_manager_secret" "credential_signing_key" {
  secret_id = "credential-signing-key"
  replication {
    auto {}
  }
  # Value set out-of-band:
  #   python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='))" \
  #     | gcloud secrets versions add credential-signing-key --data-file=-
}
