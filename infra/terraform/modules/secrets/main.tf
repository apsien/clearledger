resource "random_password" "erp_mcp_token" {
  length  = 40
  special = false
}

resource "random_password" "erp_mcp_approval_secret" {
  length  = 48
  special = false
}

resource "random_password" "gateway_api_key" {
  length  = 40
  special = false
}

resource "random_password" "worker_api_key" {
  length  = 40
  special = false
}

resource "random_password" "demo_admin_password" {
  length  = 24
  special = false
}

resource "random_password" "grafana_admin_password" {
  length  = 24
  special = false
}

resource "random_password" "origin_verify" {
  length  = 48
  special = false
}

locals {
  secret_prefix = "clearledger/${var.environment}"
  database_url  = "postgresql+psycopg://${var.db_username}:${var.db_password}@${var.db_address}:${var.db_port}/${var.db_name}?sslmode=require"
}

resource "aws_secretsmanager_secret" "db" {
  name                    = "${local.secret_prefix}/db"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "db" {
  secret_id = aws_secretsmanager_secret.db.id
  secret_string = jsonencode({
    username     = var.db_username
    password     = var.db_password
    database_url = local.database_url
  })
}

resource "aws_secretsmanager_secret" "internal_keys" {
  name                    = "${local.secret_prefix}/internal-keys"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "internal_keys" {
  secret_id = aws_secretsmanager_secret.internal_keys.id
  secret_string = jsonencode({
    erp_mcp_token           = random_password.erp_mcp_token.result
    erp_mcp_approval_secret = random_password.erp_mcp_approval_secret.result
    gateway_api_key         = random_password.gateway_api_key.result
    worker_api_key          = random_password.worker_api_key.result
  })
}

resource "aws_secretsmanager_secret" "demo_users" {
  count                   = var.auth_mode == "demo_idp" ? 1 : 0
  name                    = "${local.secret_prefix}/demo-users"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "demo_users" {
  count     = var.auth_mode == "demo_idp" ? 1 : 0
  secret_id = aws_secretsmanager_secret.demo_users[0].id
  secret_string = jsonencode({
    shared_password            = var.demo_shared_password
    admin_uses_shared_password = var.demo_admin_uses_shared_password
    admin_password             = var.demo_admin_uses_shared_password ? var.demo_shared_password : random_password.demo_admin_password.result
  })
}

resource "aws_secretsmanager_secret" "grafana" {
  name                    = "${local.secret_prefix}/grafana"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "grafana" {
  secret_id = aws_secretsmanager_secret.grafana.id
  secret_string = jsonencode({
    admin_user     = "admin"
    admin_password = random_password.grafana_admin_password.result
  })
}

resource "aws_secretsmanager_secret" "origin_verify" {
  name                    = "${local.secret_prefix}/origin-verify"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "origin_verify" {
  secret_id = aws_secretsmanager_secret.origin_verify.id
  secret_string = jsonencode({
    header_value = random_password.origin_verify.result
  })
}
