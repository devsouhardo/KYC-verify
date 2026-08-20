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
