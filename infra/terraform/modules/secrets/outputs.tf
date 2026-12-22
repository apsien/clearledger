output "db_secret_arn" {
  value = aws_secretsmanager_secret.db.arn
}

output "internal_keys_secret_arn" {
  value = aws_secretsmanager_secret.internal_keys.arn
}

output "demo_users_secret_arn" {
  value = length(aws_secretsmanager_secret.demo_users) > 0 ? aws_secretsmanager_secret.demo_users[0].arn : ""
}

output "grafana_secret_arn" {
  value = aws_secretsmanager_secret.grafana.arn
}

output "origin_verify_secret_arn" {
  value = aws_secretsmanager_secret.origin_verify.arn
}

output "origin_verify_value" {
  value     = random_password.origin_verify.result
  sensitive = true
}
