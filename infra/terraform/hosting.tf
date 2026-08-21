# G10.4 — tenant custom domains for the hosted journey (verify.<tenant> CNAME
# + managed cert), decided in favor of GCLB + Certificate Manager over Firebase
# Hosting multi-site: Firebase Hosting caps a project's site count and each
# custom domain there is a manual per-domain console/CLI verification+cert
# flow, not declarative. This is the GCP-native pattern for many-tenant
# custom domains instead, and reuses the existing `api` Cloud Run service.
#
# The whole stack is gated on var.tenant_domains: zero tenants with a custom
# domain means zero of this provisioned (ponytail: nothing to pay for or
# operate until the first enterprise tenant needs it).
#
# Default-domain tenants are entirely unaffected — this LB is additive, next
# to Firebase Hosting, never replacing it.

locals {
  has_tenant_domains = length(var.tenant_domains) > 0
}

# Static site half of the split: mirrors firebase.json's "** -> /index.html"
# SPA fallback via the GCS website not_found_page trick (a GCS backend bucket
# has no client-side-routing rewrite of its own).
resource "google_storage_bucket" "tenant_hosting" {
  count                       = local.has_tenant_domains ? 1 : 0
  name                        = "${var.project}-veritas-tenant-hosting"
  location                    = var.region
  uniform_bucket_level_access = true
  website {
    main_page_suffix = "index.html"
    not_found_page   = "index.html"
  }
}

resource "google_storage_bucket_iam_member" "tenant_hosting_public" {
  count  = local.has_tenant_domains ? 1 : 0
  bucket = google_storage_bucket.tenant_hosting[0].name
  role   = "roles/storage.objectViewer"
  member = "allUsers" # served through the LB, same public-read shape as Firebase Hosting
}

resource "google_compute_backend_bucket" "tenant_static" {
  count       = local.has_tenant_domains ? 1 : 0
  name        = "veritas-tenant-static"
  bucket_name = google_storage_bucket.tenant_hosting[0].name
  enable_cdn  = false # ponytail: add when a tenant's traffic actually wants it
}

# API half: the same Cloud Run service Firebase Hosting already rewrites
# /api/** to (google_cloud_run_v2_service_iam_member.api_public already
# allows allUsers, so this NEG needs no extra IAM).
resource "google_compute_region_network_endpoint_group" "api" {
  count                 = local.has_tenant_domains ? 1 : 0
  name                  = "veritas-tenant-api-neg"
  region                = var.region
  network_endpoint_type = "SERVERLESS"
  cloud_run {
    service = google_cloud_run_v2_service.api.name
  }
}

resource "google_compute_backend_service" "tenant_api" {
  count                 = local.has_tenant_domains ? 1 : 0
  name                  = "veritas-tenant-api"
  load_balancing_scheme = "EXTERNAL_MANAGED" # must match the forwarding rule's scheme below
  backend {
    group = google_compute_region_network_endpoint_group.api[0].id
  }
}

resource "google_compute_url_map" "tenant_domains" {
  count           = local.has_tenant_domains ? 1 : 0
  name            = "veritas-tenant-domains"
  default_service = google_compute_backend_bucket.tenant_static[0].id
  path_matcher {
    name            = "api"
    default_service = google_compute_backend_bucket.tenant_static[0].id
    path_rule {
      paths   = ["/api/*", "/.well-known/did.json"]
      service = google_compute_backend_service.tenant_api[0].id
    }
  }
  host_rule {
    hosts        = var.tenant_domains
    path_matcher = "api"
  }
}

# One DNS-authorized managed cert per tenant hostname — the tenant proves
# ownership with a one-time CNAME (tenant_domains_dns_auth output), then
# Certificate Manager issues and renews the cert with no further action.
resource "google_certificate_manager_dns_authorization" "tenant" {
  for_each = toset(var.tenant_domains)
  name     = "veritas-dnsauth-${replace(each.key, ".", "-")}"
  domain   = each.key
}

resource "google_certificate_manager_certificate" "tenant" {
  for_each = toset(var.tenant_domains)
  name     = "veritas-cert-${replace(each.key, ".", "-")}"
  managed {
    domains            = [each.key]
    dns_authorizations = [google_certificate_manager_dns_authorization.tenant[each.key].id]
  }
}

resource "google_certificate_manager_certificate_map" "tenant_domains" {
  count = local.has_tenant_domains ? 1 : 0
  name  = "veritas-tenant-domains"
}

resource "google_certificate_manager_certificate_map_entry" "tenant" {
  for_each     = toset(var.tenant_domains)
  name         = "veritas-entry-${replace(each.key, ".", "-")}"
  map          = google_certificate_manager_certificate_map.tenant_domains[0].name
  hostname     = each.key
  certificates = [google_certificate_manager_certificate.tenant[each.key].id]
}

resource "google_compute_target_https_proxy" "tenant_domains" {
  count           = local.has_tenant_domains ? 1 : 0
  name            = "veritas-tenant-domains"
  url_map         = google_compute_url_map.tenant_domains[0].id
  certificate_map = "//certificatemanager.googleapis.com/${google_certificate_manager_certificate_map.tenant_domains[0].id}"
}

resource "google_compute_global_address" "tenant_domains" {
  count = local.has_tenant_domains ? 1 : 0
  name  = "veritas-tenant-domains"
}

resource "google_compute_global_forwarding_rule" "tenant_domains_https" {
  count                 = local.has_tenant_domains ? 1 : 0
  name                  = "veritas-tenant-domains-https"
  ip_address            = google_compute_global_address.tenant_domains[0].id
  ip_protocol           = "TCP"
  port_range            = "443"
  target                = google_compute_target_https_proxy.tenant_domains[0].id
  load_balancing_scheme = "EXTERNAL_MANAGED"
}
