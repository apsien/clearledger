output "environment" {
  value = var.environment
}

output "web_url" {
  value = module.edge.web_url
}

output "api_url" {
  value = module.edge.api_url
}

output "grafana_url" {
  value = module.edge.grafana_url
}

output "ecs_cluster_name" {
  value = module.compute.cluster_name
}

output "ecs_service_names" {
  value = module.compute.service_names
}

output "api_task_definition_arn" {
  value = module.compute.api_task_definition_arn
}

output "service_subnet_ids" {
  value = var.use_private_subnets_for_services ? module.network.private_subnet_ids : module.network.public_subnet_ids
}

output "services_security_group_id" {
  value = module.network.services_security_group_id
}

output "artifacts_bucket_name" {
  value = module.messaging_storage.artifacts_bucket_name
}

output "exceptions_queue_url" {
  value = module.messaging_storage.exceptions_queue_url
}

output "shadow_queue_url" {
  value = module.messaging_storage.shadow_queue_url
}

output "db_endpoint" {
  value = module.data.db_endpoint
}

output "redis_endpoint" {
  value = module.data.redis_endpoint
}

output "grafana_secret_arn" {
  value = module.secrets.grafana_secret_arn
}
