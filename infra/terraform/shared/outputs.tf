output "aws_region" {
  value = var.aws_region
}

output "ecr_repository_urls" {
  description = "Map of ClearLedger ECR repository names to full repository URLs."
  value       = { for k, v in aws_ecr_repository.service : k => v.repository_url }
}

output "route53_zone_id" {
  description = "Route 53 hosted zone ID for clearledger.appliedaieng.com."
  value       = aws_route53_zone.clearledger.zone_id
}

output "route53_name_servers" {
  description = "NS records to delegate clearledger.appliedaieng.com at the parent DNS registrar."
  value       = aws_route53_zone.clearledger.name_servers
}

output "shared_api_keys_secret_arn" {
  description = "Secrets Manager ARN holding shared ANTHROPIC_API_KEY / VOYAGE_API_KEY."
  value       = aws_secretsmanager_secret.api_keys.arn
}

output "github_push_role_arn" {
  description = "IAM role ARN for CI image pushes from main."
  value       = aws_iam_role.github_push.arn
}

output "github_deploy_role_arn" {
  description = "Scoped IAM role ARN for staging/production/demo Terraform workflows."
  value       = aws_iam_role.github_deploy.arn
}
