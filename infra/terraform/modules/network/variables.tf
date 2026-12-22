variable "environment" {
  type = string
}

variable "aws_region" {
  type = string
}

variable "vpc_cidr" {
  type    = string
  default = "10.42.0.0/16"
}

variable "enable_nat_gateway" {
  description = "Provision 2 NAT Gateways (1 per AZ) for private-subnet ECS services in production."
  type        = bool
  default     = false
}
