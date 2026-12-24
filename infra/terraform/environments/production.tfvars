environment = "production"
aws_region  = "us-east-2"
domain_name = "clearledger.appliedaieng.com"

web_domain       = "production.clearledger.appliedaieng.com"
api_domain       = "api.production.clearledger.appliedaieng.com"
redirect_domains = []

enable_nat_gateway               = true
use_private_subnets_for_services = true
use_fargate_spot                 = false

api_desired_count     = 2
gateway_desired_count = 2
web_desired_count     = 2

db_instance_class        = "db.t4g.small"
db_multi_az              = true
db_backup_retention_days = 7

redis_node_type = "cache.t4g.small"
redis_num_nodes = 2

log_retention_days     = 30
s3_object_lock_enabled = true

# Production hard-blocks demo_idp; supply enterprise SSO URLs via -var or CI secrets
auth_mode                        = "oidc"
demo_admin_uses_shared_password  = false
grafana_anonymous_viewer_enabled = false

rollout_mode            = "hitl_copilot"
shadow_mode_enabled     = true
gateway_chat_provider   = "anthropic"
gateway_embed_provider  = "voyage"
gateway_rerank_provider = "voyage"
daily_budget_usd        = "25.000000"
