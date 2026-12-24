variable "environment" {
  type = string
}

variable "aws_region" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "service_subnet_ids" {
  description = "Public subnets in demo/staging; private subnets behind NAT in production."
  type        = list(string)
}

variable "assign_public_ip" {
  type    = bool
  default = true
}

variable "services_security_group_id" {
  type = string
}

variable "use_fargate_spot" {
  type    = bool
  default = false
}

variable "log_retention_days" {
  type    = number
  default = 7
}

variable "image_tag" {
  description = "Immutable git-SHA image tag pushed to ECR."
  type        = string
}

variable "ecr_repository_urls" {
  type = map(string)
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

variable "web_domain" {
  type = string
}

variable "api_domain" {
  type = string
}

variable "web_target_group_arn" {
  type = string
}

variable "api_target_group_arn" {
  type = string
}

variable "grafana_target_group_arn" {
  type = string
}

variable "redis_url" {
  type = string
}

variable "artifacts_bucket_name" {
  type = string
}

variable "artifacts_bucket_arn" {
  type = string
}

variable "exceptions_queue_name" {
  type = string
}

variable "exceptions_queue_arn" {
  type = string
}

variable "exceptions_dlq_arn" {
  type = string
}

variable "shadow_queue_name" {
  type = string
}

variable "shadow_queue_arn" {
  type = string
}

variable "shadow_dlq_arn" {
  type = string
}

variable "db_secret_arn" {
  type = string
}

variable "internal_keys_secret_arn" {
  type = string
}

variable "demo_users_secret_arn" {
  type    = string
  default = ""
}

variable "grafana_secret_arn" {
  type = string
}

variable "shared_api_keys_secret_arn" {
  type = string
}

variable "auth_mode" {
  type = string
}

variable "demo_admin_uses_shared_password" {
  type    = bool
  default = true
}

variable "grafana_anonymous_viewer_enabled" {
  type    = bool
  default = false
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
