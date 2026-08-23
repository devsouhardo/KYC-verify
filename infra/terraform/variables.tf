variable "project" { type = string }
variable "region" {
  type    = string
  default = "asia-southeast1"
}
variable "docai_location" {
  type    = string
  default = "us" # Document AI serves us/eu multiregions only (spec)
}
variable "image_tag" {
  type    = string
  default = "latest"
}
variable "api_min_instances" {
  type    = number
  default = 0 # 1 in prod.tfvars: kills cold starts on the applicant path
}
variable "verify_origin" {
  type    = string
  default = "http://localhost:5173"
}
variable "sql_store" {
  type    = bool
  default = false # G0.8 flip: true points the API's Store at Cloud SQL (IAM connector)
}
variable "notification_from_email" {
  type    = string
  default = "notifications@veritas.example"
}
variable "twilio_enabled" {
  type    = bool
  default = false # cost-controlled; tenants have a second opt-in in /d/settings
}
variable "twilio_account_sid" {
  type      = string
  default   = ""
  sensitive = true
}
variable "twilio_from_number" {
  type    = string
  default = ""
}

# Set only while a credential signing key is being rotated: the public halves
# (base64url raw Ed25519, comma-separated) that did.json must list beside the
# active key. Also the lever that keeps pre-G6.T6 credentials resolvable, by
# publishing the report key's public half until the last of them expires.
# See docs/credentials.html for the runbook.
variable "vc_published_keys" {
  type    = string
  default = ""
}

# Tenant hosted-journey CNAMEs (G10.4). Empty = no custom-domain LB
# provisioned at all — the whole stack in hosting.tf is skipped until the
# first tenant needs one. Add a hostname here, terraform apply, hand the
# tenant the two DNS records from the tenant_domains_* outputs, then set
# customers.custom_domain (mint-key.py --custom-domain) once its cert is ACTIVE.
variable "tenant_domains" {
  type    = list(string)
  default = []
}
