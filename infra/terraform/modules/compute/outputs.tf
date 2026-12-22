output "cluster_name" {
  value = aws_ecs_cluster.main.name
}

output "cluster_arn" {
  value = aws_ecs_cluster.main.arn
}

output "api_task_definition_arn" {
  value = aws_ecs_task_definition.api.arn
}

output "internal_dns_namespace" {
  value = aws_service_discovery_private_dns_namespace.internal.name
}

output "service_names" {
  value = [
    aws_ecs_service.api.name,
    aws_ecs_service.erp_mcp.name,
    aws_ecs_service.gateway.name,
    aws_ecs_service.worker.name,
    aws_ecs_service.web.name,
    aws_ecs_service.observability.name,
  ]
}
