variable "project_id" {
  type = string
}

variable "bq_location" {
  type    = string
  default = "US"
}

variable "billing_account" {
  description = "Billing account ID (XXXXXX-XXXXXX-XXXXXX), for the budget alert."
  type        = string
}

variable "github_repo" {
  description = "owner/name of the GitHub repo allowed to run the daily job."
  type        = string
}

variable "monthly_budget" {
  description = "Budget amount, in the billing account's currency."
  type        = number
  default     = 1
}
