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
