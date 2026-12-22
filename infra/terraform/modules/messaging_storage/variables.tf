variable "environment" {
  type = string
}

variable "account_id" {
  type = string
}

variable "s3_object_lock_enabled" {
  description = "Enable S3 Object Lock (WORM governance retention) for SOX audit bundles in production."
  type        = bool
  default     = false
}
