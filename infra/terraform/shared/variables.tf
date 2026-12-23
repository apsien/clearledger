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

variable "github_repo_oidc_immutable" {
  description = "Optional immutable GitHub OIDC owner@id/repo@id subject format emitted by GitHub Actions."
  type        = string
  default     = "apsien@364947778/clearledger@1508717557"
}

variable "create_github_oidc_provider" {
  description = "Create token.actions.githubusercontent.com OIDC provider (set false if reusing an existing provider in the same AWS account)."
  type        = bool
  default     = true
}

variable "ecr_keep_last_tagged_images" {
  description = "Number of tagged images to retain per ECR repository."
  type        = number
  default     = 20
}
