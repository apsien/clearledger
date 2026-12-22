variable "environment" {
  type = string
}

variable "auth_mode" {
  type = string
}

variable "demo_shared_password" {
  type    = string
  default = "try-clearledger"
}

variable "demo_admin_uses_shared_password" {
  type    = bool
  default = true
}

variable "db_username" {
  type = string
}

variable "db_password" {
  type      = string
  sensitive = true
}

variable "db_address" {
  type = string
}

variable "db_port" {
  type = number
}

variable "db_name" {
  type = string
}
