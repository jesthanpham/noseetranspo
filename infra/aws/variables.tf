variable "project" {
  type    = string
  default = "transit"
}

variable "region" {
  type    = string
  default = "ca-central-1"
}

variable "alert_email" {
  description = "Where alarms and budget warnings are emailed."
  type        = string
}

variable "github_repo" {
  description = "owner/name of the GitHub repo allowed to deploy and run the daily job."
  type        = string
}

variable "feeds" {
  description = "GTFS-realtime feed name -> URL, from OC Transpo's developer portal."
  type        = map(string)
}

variable "static_gtfs_url" {
  description = "URL of the GTFS static zip."
  type        = string
}

variable "image_tag" {
  description = "Collector image tag in ECR. The deploy workflow pushes the commit SHA."
  type        = string
  default     = "latest"
}

variable "monthly_budget_usd" {
  type    = number
  default = 1
}
