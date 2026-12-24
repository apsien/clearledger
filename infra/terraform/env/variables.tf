variable "environment" {
  description = "Target ClearLedger environment profile (demo, staging, or production)."
  type        = string

  validation {
    condition     = contains(["demo", "staging", "production"], var.environment)
    error_message = "environment must be one of: demo, staging, production."
  }
}

variable "aws_region" {
  type    = string
  default = "us-east-2"
}

variable "domain_name" {
  description = "Delegated Route 53 hosted zone created by infra/terraform/shared."
  type        = string
  default     = "clearledger.appliedaieng.com"
}

variable "web_domain" {
  description = "Public HTTPS hostname for the ClearLedger web app."
  type        = string
}

variable "api_domain" {
  description = "Public HTTPS hostname for the ClearLedger API and Grafana (/grafana/)."
  type        = string
}

variable "redirect_domains" {
  description = "Optional extra hostnames redirected with 301 to web_domain."
  type        = list(string)
  default     = []
}

variable "vpc_cidr" {
  type    = string
  default = "10.42.0.0/16"
}

variable "enable_nat_gateway" {
  type    = bool
  default = false
}

variable "use_private_subnets_for_services" {
  type    = bool
  default = false
}

variable "use_fargate_spot" {
  type    = bool
  default = false
}

variable "api_desired_count" {
  type    = number
  default = 1
}

variable "gateway_desired_count" {
  type    = number
  default = 1
}

variable "web_desired_count" {
  type    = number
  default = 1
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "db_multi_az" {
  type    = bool
  default = false
}

variable "db_backup_retention_days" {
  type    = number
  default = 1
}

variable "redis_node_type" {
  type    = string
  default = "cache.t4g.micro"
}

variable "redis_num_nodes" {
  type    = number
  default = 1
}

variable "log_retention_days" {
  type    = number
  default = 7
}

variable "s3_object_lock_enabled" {
  type    = bool
  default = false
}

variable "image_tag" {
  description = "Immutable git-SHA image tag to deploy across all 6 ECR repositories."
  type        = string
}

variable "auth_mode" {
  description = "Authentication mode: demo_idp (demo/staging only) or oidc (required in production)."
  type        = string
  default     = "demo_idp"

  validation {
    condition     = contains(["demo_idp", "oidc"], var.auth_mode)
    error_message = "auth_mode must be demo_idp or oidc."
  }
}

variable "demo_shared_password" {
  type    = string
  default = "try-clearledger"
}

variable "demo_admin_uses_shared_password" {
  description = "When true, maya.admin uses the published demo password; when false, Secrets Manager holds a random password."
  type        = bool
  default     = true
}

variable "grafana_anonymous_viewer_enabled" {
  description = "Allow read-only anonymous Viewer access in Grafana (enabled in demo only; false in staging/production)."
  type        = bool
  default     = false
}

variable "oidc_issuer_url" {
  type    = string
  default = ""
}

variable "oidc_jwks_url" {
  type    = string
  default = ""
}

variable "oidc_audience" {
  type    = string
  default = "clearledger-api"
}

variable "oidc_role_claim" {
  type    = string
  default = "roles"
}

variable "rollout_mode" {
  type    = string
  default = "hitl_copilot"
}

variable "shadow_mode_enabled" {
  type    = bool
  default = false
}

variable "gateway_chat_provider" {
  type    = string
  default = "stub"
}

variable "gateway_embed_provider" {
  type    = string
  default = "stub"
}

variable "gateway_rerank_provider" {
  type    = string
  default = "noop"
}

variable "daily_budget_usd" {
  type    = string
  default = "5.000000"
}
