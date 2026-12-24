environment = "staging"
aws_region  = "us-east-2"
domain_name = "clearledger.appliedaieng.com"

web_domain       = "staging.clearledger.appliedaieng.com"
api_domain       = "api.staging.clearledger.appliedaieng.com"
redirect_domains = []

enable_nat_gateway               = false
use_private_subnets_for_services = false
use_fargate_spot                 = false

api_desired_count     = 1
gateway_desired_count = 1
web_desired_count     = 1

db_instance_class        = "db.t4g.micro"
db_multi_az              = false
db_backup_retention_days = 1

redis_node_type = "cache.t4g.micro"
redis_num_nodes = 1

log_retention_days     = 7
s3_object_lock_enabled = false

auth_mode                        = "demo_idp"
demo_shared_password             = "try-clearledger"
demo_admin_uses_shared_password  = false
grafana_anonymous_viewer_enabled = false

rollout_mode            = "hitl_copilot"
shadow_mode_enabled     = true
gateway_chat_provider   = "anthropic"
gateway_embed_provider  = "voyage"
gateway_rerank_provider = "voyage"
daily_budget_usd        = "5.000000"
