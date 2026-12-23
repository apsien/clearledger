output "db_secret_arn" {
  value = aws_secretsmanager_secret_version.db.secret_arn
}

output "internal_keys_secret_arn" {
  value = aws_secretsmanager_secret_version.internal_keys.secret_arn
}

output "demo_users_secret_arn" {
  value = length(aws_secretsmanager_secret_version.demo_users) > 0 ? aws_secretsmanager_secret_version.demo_users[0].secret_arn : ""
}

output "grafana_secret_arn" {
  value = aws_secretsmanager_secret_version.grafana.secret_arn
}

output "origin_verify_secret_arn" {
  value = aws_secretsmanager_secret_version.origin_verify.secret_arn
}

output "origin_verify_value" {
  value     = random_password.origin_verify.result
  sensitive = true
}
