output "alb_dns_name" {
  value = aws_lb.main.dns_name
}

output "web_target_group_arn" {
  value = aws_lb_target_group.web.arn
}

output "api_target_group_arn" {
  value = aws_lb_target_group.api.arn
}

output "grafana_target_group_arn" {
  value = aws_lb_target_group.grafana.arn
}

output "web_cloudfront_id" {
  value = aws_cloudfront_distribution.web.id
}

output "api_cloudfront_id" {
  value = aws_cloudfront_distribution.api.id
}

output "web_url" {
  value = "https://${var.web_domain}"
}

output "api_url" {
  value = "https://${var.api_domain}"
}

output "grafana_url" {
  value = "https://${var.api_domain}/grafana/"
}
