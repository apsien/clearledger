data "aws_caller_identity" "current" {}

data "aws_route53_zone" "clearledger" {
  name         = var.domain_name
  private_zone = false
}

data "aws_secretsmanager_secret" "shared_api_keys" {
  name = "clearledger/shared/api-keys"
}

locals {
  ecr_names = toset([
    "clearledger-api",
    "clearledger-erp-mcp",
    "clearledger-gateway",
    "clearledger-worker",
    "clearledger-web",
    "clearledger-observability",
  ])
}

data "aws_ecr_repository" "service" {
  for_each = local.ecr_names
  name     = each.value
}

# Hard safety guard at plan time: production must never run demo_idp
check "production_requires_oidc" {
  assert {
    condition     = var.environment != "production" || var.auth_mode == "oidc"
    error_message = "AUTH_MODE=demo_idp is forbidden in production; configure enterprise OIDC."
  }
}

resource "random_password" "db_password" {
  length  = 28
  special = false
}

module "network" {
  source = "../modules/network"

  environment        = var.environment
  aws_region         = var.aws_region
  vpc_cidr           = var.vpc_cidr
  enable_nat_gateway = var.enable_nat_gateway
}

module "data" {
  source = "../modules/data"

  environment              = var.environment
  private_subnet_ids       = module.network.private_subnet_ids
  data_security_group_id   = module.network.data_security_group_id
  db_instance_class        = var.db_instance_class
  db_multi_az              = var.db_multi_az
  db_backup_retention_days = var.db_backup_retention_days
  db_username              = "clearledger"
  db_password              = random_password.db_password.result
  redis_node_type          = var.redis_node_type
  redis_num_nodes          = var.redis_num_nodes
}

module "messaging_storage" {
  source = "../modules/messaging_storage"

  environment            = var.environment
  account_id             = data.aws_caller_identity.current.account_id
  s3_object_lock_enabled = var.s3_object_lock_enabled
}

module "secrets" {
  source = "../modules/secrets"

  environment                     = var.environment
  auth_mode                       = var.auth_mode
  demo_shared_password            = var.demo_shared_password
  demo_admin_uses_shared_password = var.demo_admin_uses_shared_password
  db_username                     = "clearledger"
  db_password                     = random_password.db_password.result
  db_address                      = module.data.db_address
  db_port                         = module.data.db_port
  db_name                         = module.data.db_name
}

module "edge" {
  source = "../modules/edge"

  providers = {
    aws           = aws
    aws.us_east_1 = aws.us_east_1
  }

  environment           = var.environment
  vpc_id                = module.network.vpc_id
  public_subnet_ids     = module.network.public_subnet_ids
  alb_security_group_id = module.network.alb_security_group_id
  route53_zone_id       = data.aws_route53_zone.clearledger.zone_id
  web_domain            = var.web_domain
  api_domain            = var.api_domain
  redirect_domains      = var.redirect_domains
  origin_verify_secret  = module.secrets.origin_verify_value
}

module "compute" {
  source = "../modules/compute"

  environment                      = var.environment
  aws_region                       = var.aws_region
  vpc_id                           = module.network.vpc_id
  service_subnet_ids               = var.use_private_subnets_for_services ? module.network.private_subnet_ids : module.network.public_subnet_ids
  assign_public_ip                 = !var.use_private_subnets_for_services
  services_security_group_id       = module.network.services_security_group_id
  use_fargate_spot                 = var.use_fargate_spot
  log_retention_days               = var.log_retention_days
  image_tag                        = var.image_tag
  ecr_repository_urls              = { for k, v in data.aws_ecr_repository.service : k => v.repository_url }
  api_desired_count                = var.api_desired_count
  gateway_desired_count            = var.gateway_desired_count
  web_desired_count                = var.web_desired_count
  web_domain                       = var.web_domain
  api_domain                       = var.api_domain
  web_target_group_arn             = module.edge.web_target_group_arn
  api_target_group_arn             = module.edge.api_target_group_arn
  grafana_target_group_arn         = module.edge.grafana_target_group_arn
  redis_url                        = module.data.redis_url
  artifacts_bucket_name            = module.messaging_storage.artifacts_bucket_name
  artifacts_bucket_arn             = module.messaging_storage.artifacts_bucket_arn
  exceptions_queue_name            = module.messaging_storage.exceptions_queue_name
  exceptions_queue_arn             = module.messaging_storage.exceptions_queue_arn
  exceptions_dlq_arn               = module.messaging_storage.exceptions_dlq_arn
  shadow_queue_name                = module.messaging_storage.shadow_queue_name
  shadow_queue_arn                 = module.messaging_storage.shadow_queue_arn
  shadow_dlq_arn                   = module.messaging_storage.shadow_dlq_arn
  db_secret_arn                    = module.secrets.db_secret_arn
  internal_keys_secret_arn         = module.secrets.internal_keys_secret_arn
  demo_users_secret_arn            = module.secrets.demo_users_secret_arn
  grafana_secret_arn               = module.secrets.grafana_secret_arn
  shared_api_keys_secret_arn       = data.aws_secretsmanager_secret.shared_api_keys.arn
  auth_mode                        = var.auth_mode
  demo_admin_uses_shared_password  = var.demo_admin_uses_shared_password
  grafana_anonymous_viewer_enabled = var.grafana_anonymous_viewer_enabled
  oidc_issuer_url                  = var.oidc_issuer_url
  oidc_jwks_url                    = var.oidc_jwks_url
  oidc_audience                    = var.oidc_audience
  oidc_role_claim                  = var.oidc_role_claim
  rollout_mode                     = var.rollout_mode
  shadow_mode_enabled              = var.shadow_mode_enabled
  gateway_chat_provider            = var.gateway_chat_provider
  gateway_embed_provider           = var.gateway_embed_provider
  gateway_rerank_provider          = var.gateway_rerank_provider
  daily_budget_usd                 = var.daily_budget_usd
}
