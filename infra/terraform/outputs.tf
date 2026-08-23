output "api_url" { value = google_cloud_run_v2_service.api.uri }
output "face_url" { value = google_cloud_run_v2_service.face.uri }
output "uploads_bucket" { value = google_storage_bucket.uploads.name }
output "evidence_bucket" { value = google_storage_bucket.evidence.name }
output "docai_processor_ocr" { value = google_document_ai_processor.ocr.id }
output "webhook_queue" { value = google_cloud_tasks_queue.webhooks.id }
output "notification_queue" { value = google_cloud_tasks_queue.notifications.id }
# DSN pieces for the SQLStore adapter (G0.3 wires these into the api env).
output "pg_connection_name" { value = google_sql_database_instance.pg.connection_name }
output "pg_database" { value = google_sql_database.veritas.name }
output "pg_iam_user" { value = google_sql_user.api.name }

# G10.4 — what to hand a tenant onboarding a custom domain: the DNS-auth CNAME
# (ownership proof, one-time) and the LB's IP (the CNAME/A their verify
# hostname points at). Empty until var.tenant_domains carries their hostname.
output "tenant_domains_lb_ip" {
  value = local.has_tenant_domains ? google_compute_global_address.tenant_domains[0].address : null
}
output "tenant_domains_dns_auth" {
  value = {
    for d, a in google_certificate_manager_dns_authorization.tenant :
    d => { name = a.dns_resource_record[0].name, type = a.dns_resource_record[0].type, data = a.dns_resource_record[0].data }
  }
}
