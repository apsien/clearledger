variable "environment" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "public_subnet_ids" {
  type = list(string)
}

variable "alb_security_group_id" {
  type = string
}

variable "route53_zone_id" {
  type = string
}

variable "web_domain" {
  type = string
}

variable "api_domain" {
  type = string
}

variable "redirect_domains" {
  description = "Optional extra hostnames (e.g., clearledger.appliedaieng.com, demo.*) redirected to web_domain."
  type        = list(string)
  default     = []
}

variable "origin_verify_secret" {
  description = "Shared secret sent by CloudFront in X-Origin-Verify and enforced on ALB listener rules."
  type        = string
  sensitive   = true
}
