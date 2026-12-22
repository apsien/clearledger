variable "aws_region" {
  description = "Primary AWS region for ClearLedger resources."
  type        = string
  default     = "us-east-2"
}

variable "domain_name" {
  description = "Delegated Route 53 hosted zone for ClearLedger environments."
  type        = string
  default     = "clearledger.appliedaieng.com"
}

variable "github_repo" {
  description = "GitHub repository slug (owner/repo) allowed to assume OIDC roles."
  type        = string
  default     = "apsien/clearledger"
}

variable "create_github_oidc_provider" {
  description = "Set true only if token.actions.githubusercontent.com does not already exist in the AWS account."
  type        = bool
  default     = false
}

variable "ecr_keep_last_tagged_images" {
  description = "Number of tagged images to retain per ECR repository."
  type        = number
  default     = 20
}
