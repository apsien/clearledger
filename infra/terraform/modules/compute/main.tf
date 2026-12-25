locals {
  name_prefix = "clearledger-${var.environment}"
  dns_domain  = "${var.environment}.clearledger.internal"

  effective_oidc_issuer = (
    var.auth_mode == "demo_idp"
    ? "https://${var.api_domain}/auth/demo"
    : var.oidc_issuer_url
  )
  effective_oidc_jwks = (
    var.auth_mode == "demo_idp"
    ? "https://${var.api_domain}/auth/demo/.well-known/jwks.json"
    : var.oidc_jwks_url
  )

  capacity_provider = var.use_fargate_spot ? "FARGATE_SPOT" : "FARGATE"
  otel_endpoint     = "http://observability.${local.dns_domain}:4318"

  discovery_services = toset(["api", "erp-mcp", "gateway", "worker", "observability"])
}

resource "aws_ecs_cluster" "main" {
  name = local.name_prefix

  setting {
    name  = "containerInsights"
    value = var.environment == "production" ? "enabled" : "disabled"
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name       = aws_ecs_cluster.main.name
  capacity_providers = ["FARGATE", "FARGATE_SPOT"]

  default_capacity_provider_strategy {
    capacity_provider = local.capacity_provider
    weight            = 1
  }
}

resource "aws_service_discovery_private_dns_namespace" "internal" {
  name        = local.dns_domain
  description = "Private Cloud Map DNS for ClearLedger ${var.environment} services"
  vpc         = var.vpc_id
}

resource "aws_service_discovery_service" "internal" {
  for_each = local.discovery_services
  name     = each.value

  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.internal.id
    dns_records {
      ttl  = 10
      type = "A"
    }
    routing_policy = "MULTIVALUE"
  }
}

resource "aws_cloudwatch_log_group" "service" {
  for_each          = local.services
  name              = "/clearledger/${var.environment}/${each.value}"
  retention_in_days = var.log_retention_days
}

# 1. API Service
resource "aws_ecs_task_definition" "api" {
  family                   = "${local.name_prefix}-api"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.execution["api"].arn
  task_role_arn            = aws_iam_role.task["api"].arn

  container_definitions = jsonencode([
    {
      name         = "api"
      image        = "${var.ecr_repository_urls["clearledger-api"]}:${var.image_tag}"
      essential    = true
      command      = ["uvicorn", "clearledger_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
      portMappings = [{ containerPort = 8000, protocol = "tcp" }]
      environment = [
        { name = "CLEARLEDGER_ENV", value = var.environment },
        { name = "CLEARLEDGER_GIT_SHA", value = var.image_tag },
        { name = "AWS_REGION", value = var.aws_region },
        { name = "CLEARLEDGER_ARTIFACTS_BUCKET", value = var.artifacts_bucket_name },
        { name = "CLEARLEDGER_EXCEPTIONS_QUEUE", value = var.exceptions_queue_name },
        { name = "CLEARLEDGER_SHADOW_QUEUE", value = var.shadow_queue_name },
        { name = "ROLLOUT_MODE", value = var.rollout_mode },
        { name = "SHADOW_MODE_ENABLED", value = tostring(var.shadow_mode_enabled) },
        { name = "GATEWAY_URL", value = "http://gateway.${local.dns_domain}:8002" },
        { name = "WORKER_URL", value = "http://worker.${local.dns_domain}:8003" },
        { name = "CORS_ORIGINS", value = "https://${var.web_domain}" },
        { name = "AUTH_MODE", value = var.auth_mode },
        { name = "OIDC_ISSUER_URL", value = local.effective_oidc_issuer },
        { name = "OIDC_JWKS_URL", value = local.effective_oidc_jwks },
        { name = "OIDC_AUDIENCE", value = var.oidc_audience },
        { name = "OIDC_ROLE_CLAIM", value = var.oidc_role_claim },
        { name = "DEMO_ADMIN_USE_SHARED_PASSWORD", value = tostring(var.demo_admin_uses_shared_password) },
        { name = "OTEL_ENABLED", value = "true" },
        { name = "OTEL_EXPORTER_OTLP_ENDPOINT", value = local.otel_endpoint },
      ]
      secrets = concat(
        [
          { name = "DATABASE_URL", valueFrom = "${var.db_secret_arn}:database_url::" },
          { name = "GATEWAY_API_KEY", valueFrom = "${var.internal_keys_secret_arn}:gateway_api_key::" },
          { name = "WORKER_API_KEY", valueFrom = "${var.internal_keys_secret_arn}:worker_api_key::" },
        ],
        var.auth_mode == "demo_idp" ? [
          { name = "DEMO_SHARED_PASSWORD", valueFrom = "${var.demo_users_secret_arn}:shared_password::" },
          { name = "DEMO_ADMIN_PASSWORD", valueFrom = "${var.demo_users_secret_arn}:admin_password::" },
        ] : []
      )
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["api"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "ecs"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "api" {
  name            = "${local.name_prefix}-api"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.api.arn
  desired_count   = var.api_desired_count

  capacity_provider_strategy {
    capacity_provider = local.capacity_provider
    weight            = 1
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.service_subnet_ids
    security_groups  = [var.services_security_group_id]
    assign_public_ip = var.assign_public_ip
  }

  load_balancer {
    target_group_arn = var.api_target_group_arn
    container_name   = "api"
    container_port   = 8000
  }

  service_registries {
    registry_arn = aws_service_discovery_service.internal["api"].arn
  }

  depends_on = [
    aws_iam_role_policy_attachment.execution_base,
    aws_iam_role_policy.execution_secrets,
  ]
}

# 2. ERP & Bank MCP Server
resource "aws_ecs_task_definition" "erp_mcp" {
  family                   = "${local.name_prefix}-erp-mcp"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.execution["erp-mcp"].arn
  task_role_arn            = aws_iam_role.task["erp-mcp"].arn

  container_definitions = jsonencode([
    {
      name         = "erp-mcp"
      image        = "${var.ecr_repository_urls["clearledger-erp-mcp"]}:${var.image_tag}"
      essential    = true
      command      = ["uvicorn", "clearledger_erp_mcp.main:app", "--host", "0.0.0.0", "--port", "8001"]
      portMappings = [{ containerPort = 8001, protocol = "tcp" }]
      environment = [
        { name = "CLEARLEDGER_ENV", value = var.environment },
        { name = "CLEARLEDGER_GIT_SHA", value = var.image_tag },
        { name = "AWS_REGION", value = var.aws_region },
        { name = "CLEARLEDGER_ARTIFACTS_BUCKET", value = var.artifacts_bucket_name },
        { name = "OTEL_ENABLED", value = "true" },
        { name = "OTEL_EXPORTER_OTLP_ENDPOINT", value = local.otel_endpoint },
      ]
      secrets = [
        { name = "DATABASE_URL", valueFrom = "${var.db_secret_arn}:database_url::" },
        { name = "ERP_MCP_TOKEN", valueFrom = "${var.internal_keys_secret_arn}:erp_mcp_token::" },
        { name = "ERP_MCP_APPROVAL_SECRET", valueFrom = "${var.internal_keys_secret_arn}:erp_mcp_approval_secret::" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["erp-mcp"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "ecs"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "erp_mcp" {
  name            = "${local.name_prefix}-erp-mcp"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.erp_mcp.arn
  desired_count   = 1

  capacity_provider_strategy {
    capacity_provider = local.capacity_provider
    weight            = 1
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.service_subnet_ids
    security_groups  = [var.services_security_group_id]
    assign_public_ip = var.assign_public_ip
  }

  service_registries {
    registry_arn = aws_service_discovery_service.internal["erp-mcp"].arn
  }

  depends_on = [
    aws_iam_role_policy_attachment.execution_base,
    aws_iam_role_policy.execution_secrets,
  ]
}

# 3. Dedicated LLM & RAG Gateway
resource "aws_ecs_task_definition" "gateway" {
  family                   = "${local.name_prefix}-gateway"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.execution["gateway"].arn
  task_role_arn            = aws_iam_role.task["gateway"].arn

  container_definitions = jsonencode([
    {
      name         = "gateway"
      image        = "${var.ecr_repository_urls["clearledger-gateway"]}:${var.image_tag}"
      essential    = true
      command      = ["uvicorn", "clearledger_gateway.main:app", "--host", "0.0.0.0", "--port", "8002"]
      portMappings = [{ containerPort = 8002, protocol = "tcp" }]
      environment = [
        { name = "CLEARLEDGER_ENV", value = var.environment },
        { name = "CLEARLEDGER_GIT_SHA", value = var.image_tag },
        { name = "AWS_REGION", value = var.aws_region },
        { name = "REDIS_URL", value = var.redis_url },
        { name = "GATEWAY_CHAT_PROVIDER", value = var.gateway_chat_provider },
        { name = "GATEWAY_CHAT_FAILOVER_PROVIDER", value = "bedrock" },
        { name = "GATEWAY_EMBED_PROVIDER", value = var.gateway_embed_provider },
        { name = "GATEWAY_RERANK_PROVIDER", value = var.gateway_rerank_provider },
        { name = "DAILY_BUDGET_USD", value = var.daily_budget_usd },
        { name = "OTEL_ENABLED", value = "true" },
        { name = "OTEL_EXPORTER_OTLP_ENDPOINT", value = local.otel_endpoint },
      ]
      secrets = [
        { name = "GATEWAY_API_KEY", valueFrom = "${var.internal_keys_secret_arn}:gateway_api_key::" },
        { name = "ANTHROPIC_API_KEY", valueFrom = "${var.shared_api_keys_secret_arn}:ANTHROPIC_API_KEY::" },
        { name = "VOYAGE_API_KEY", valueFrom = "${var.shared_api_keys_secret_arn}:VOYAGE_API_KEY::" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["gateway"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "ecs"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "gateway" {
  name            = "${local.name_prefix}-gateway"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.gateway.arn
  desired_count   = var.gateway_desired_count

  capacity_provider_strategy {
    capacity_provider = local.capacity_provider
    weight            = 1
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.service_subnet_ids
    security_groups  = [var.services_security_group_id]
    assign_public_ip = var.assign_public_ip
  }

  service_registries {
    registry_arn = aws_service_discovery_service.internal["gateway"].arn
  }

  depends_on = [
    aws_iam_role_policy_attachment.execution_base,
    aws_iam_role_policy.execution_secrets,
  ]
}

# 4. Tier-2 LangGraph & Shadow Worker
resource "aws_ecs_task_definition" "worker" {
  family                   = "${local.name_prefix}-worker"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.execution["worker"].arn
  task_role_arn            = aws_iam_role.task["worker"].arn

  container_definitions = jsonencode([
    {
      name         = "worker"
      image        = "${var.ecr_repository_urls["clearledger-worker"]}:${var.image_tag}"
      essential    = true
      command      = ["uvicorn", "clearledger_worker.main:app", "--host", "0.0.0.0", "--port", "8003"]
      portMappings = [{ containerPort = 8003, protocol = "tcp" }]
      environment = [
        { name = "CLEARLEDGER_ENV", value = var.environment },
        { name = "CLEARLEDGER_GIT_SHA", value = var.image_tag },
        { name = "AWS_REGION", value = var.aws_region },
        { name = "CLEARLEDGER_ARTIFACTS_BUCKET", value = var.artifacts_bucket_name },
        { name = "CLEARLEDGER_EXCEPTIONS_QUEUE", value = var.exceptions_queue_name },
        { name = "CLEARLEDGER_SHADOW_QUEUE", value = var.shadow_queue_name },
        { name = "ERP_MCP_URL", value = "http://erp-mcp.${local.dns_domain}:8001/mcp" },
        { name = "GATEWAY_URL", value = "http://gateway.${local.dns_domain}:8002" },
        { name = "WORKER_SQS_ENABLED", value = "true" },
        { name = "WORKER_SHADOW_SQS_ENABLED", value = "true" },
        { name = "OTEL_ENABLED", value = "true" },
        { name = "OTEL_EXPORTER_OTLP_ENDPOINT", value = local.otel_endpoint },
      ]
      secrets = [
        { name = "DATABASE_URL", valueFrom = "${var.db_secret_arn}:database_url::" },
        { name = "ERP_MCP_TOKEN", valueFrom = "${var.internal_keys_secret_arn}:erp_mcp_token::" },
        { name = "ERP_MCP_APPROVAL_SECRET", valueFrom = "${var.internal_keys_secret_arn}:erp_mcp_approval_secret::" },
        { name = "GATEWAY_API_KEY", valueFrom = "${var.internal_keys_secret_arn}:gateway_api_key::" },
        { name = "WORKER_API_KEY", valueFrom = "${var.internal_keys_secret_arn}:worker_api_key::" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["worker"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "ecs"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "worker" {
  name            = "${local.name_prefix}-worker"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.worker.arn
  desired_count   = 1

  capacity_provider_strategy {
    capacity_provider = local.capacity_provider
    weight            = 1
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.service_subnet_ids
    security_groups  = [var.services_security_group_id]
    assign_public_ip = var.assign_public_ip
  }

  service_registries {
    registry_arn = aws_service_discovery_service.internal["worker"].arn
  }

  depends_on = [
    aws_iam_role_policy_attachment.execution_base,
    aws_iam_role_policy.execution_secrets,
  ]
}

# 5. Next.js Web Dashboard
resource "aws_ecs_task_definition" "web" {
  family                   = "${local.name_prefix}-web"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.execution["web"].arn
  task_role_arn            = aws_iam_role.task["web"].arn

  container_definitions = jsonencode([
    {
      name         = "web"
      image        = "${var.ecr_repository_urls["clearledger-web"]}:${var.image_tag}"
      essential    = true
      portMappings = [{ containerPort = 3000, protocol = "tcp" }]
      environment = [
        { name = "CLEARLEDGER_ENV", value = var.environment },
        { name = "CLEARLEDGER_GIT_SHA", value = var.image_tag },
        { name = "NEXT_PUBLIC_API_URL", value = "https://${var.api_domain}" },
        { name = "GRAFANA_PUBLIC_URL", value = "https://${var.api_domain}/grafana/" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["web"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "ecs"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "web" {
  name            = "${local.name_prefix}-web"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.web.arn
  desired_count   = var.web_desired_count

  capacity_provider_strategy {
    capacity_provider = local.capacity_provider
    weight            = 1
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.service_subnet_ids
    security_groups  = [var.services_security_group_id]
    assign_public_ip = var.assign_public_ip
  }

  load_balancer {
    target_group_arn = var.web_target_group_arn
    container_name   = "web"
    container_port   = 3000
  }

  depends_on = [
    aws_iam_role_policy_attachment.execution_base,
    aws_iam_role_policy.execution_secrets,
  ]
}

# 6. Bundled Observability Task (init-config + OTel Collector, Prometheus, Alertmanager, Loki, Tempo, Grafana)
resource "aws_ecs_task_definition" "observability" {
  family                   = "${local.name_prefix}-observability"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "1024"
  memory                   = "2048"
  execution_role_arn       = aws_iam_role.execution["observability"].arn
  task_role_arn            = aws_iam_role.task["observability"].arn

  volume {
    name = "obs-config"
  }

  container_definitions = jsonencode([
    {
      name        = "config-init"
      image       = "${var.ecr_repository_urls["clearledger-observability"]}:${var.image_tag}"
      essential   = false
      mountPoints = [{ sourceVolume = "obs-config", containerPath = "/shared-config", readOnly = false }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["observability"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "config-init"
        }
      }
    },
    {
      name         = "otel-collector"
      image        = "otel/opentelemetry-collector-contrib:0.165.0"
      essential    = true
      command      = ["--config=/shared-config/otel-collector.yaml"]
      portMappings = [{ containerPort = 4318, protocol = "tcp" }, { containerPort = 8889, protocol = "tcp" }]
      dependsOn    = [{ containerName = "config-init", condition = "SUCCESS" }]
      mountPoints  = [{ sourceVolume = "obs-config", containerPath = "/shared-config", readOnly = true }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["observability"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "otel-collector"
        }
      }
    },
    {
      name        = "tempo"
      image       = "grafana/tempo:2.10.1"
      essential   = true
      command     = ["-config.file=/shared-config/tempo-config.yaml"]
      dependsOn   = [{ containerName = "config-init", condition = "SUCCESS" }]
      mountPoints = [{ sourceVolume = "obs-config", containerPath = "/shared-config", readOnly = true }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["observability"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "tempo"
        }
      }
    },
    {
      name        = "loki"
      image       = "grafana/loki:3.7.1"
      essential   = true
      command     = ["-config.file=/shared-config/loki-config.yaml"]
      dependsOn   = [{ containerName = "config-init", condition = "SUCCESS" }]
      mountPoints = [{ sourceVolume = "obs-config", containerPath = "/shared-config", readOnly = true }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["observability"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "loki"
        }
      }
    },
    {
      name        = "alertmanager"
      image       = "prom/alertmanager:v0.35.0"
      essential   = true
      command     = ["--config.file=/shared-config/alertmanager.yml"]
      dependsOn   = [{ containerName = "config-init", condition = "SUCCESS" }]
      mountPoints = [{ sourceVolume = "obs-config", containerPath = "/shared-config", readOnly = true }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["observability"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "alertmanager"
        }
      }
    },
    {
      name        = "prometheus"
      image       = "prom/prometheus:v3.16.0"
      essential   = true
      command     = ["--config.file=/shared-config/prometheus.yml", "--storage.tsdb.retention.time=3d"]
      dependsOn   = [{ containerName = "config-init", condition = "SUCCESS" }]
      mountPoints = [{ sourceVolume = "obs-config", containerPath = "/shared-config", readOnly = true }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["observability"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "prometheus"
        }
      }
    },
    {
      name         = "grafana"
      image        = "grafana/grafana:13.3.2"
      essential    = true
      portMappings = [{ containerPort = 3000, protocol = "tcp" }]
      dependsOn    = [{ containerName = "config-init", condition = "SUCCESS" }]
      mountPoints  = [{ sourceVolume = "obs-config", containerPath = "/shared-config", readOnly = true }]
      environment = [
        { name = "GF_SERVER_ROOT_URL", value = "https://${var.api_domain}/grafana/" },
        { name = "GF_SERVER_SERVE_FROM_SUB_PATH", value = "true" },
        { name = "GF_USERS_ALLOW_SIGN_UP", value = "false" },
        { name = "GF_AUTH_ANONYMOUS_ENABLED", value = var.grafana_anonymous_viewer_enabled ? "true" : "false" },
        { name = "GF_AUTH_ANONYMOUS_ORG_ROLE", value = "Viewer" },
        { name = "GF_USERS_VIEWERS_CAN_EDIT", value = var.grafana_anonymous_viewer_enabled ? "true" : "false" },
        { name = "GF_PATHS_PROVISIONING", value = "/shared-config/grafana/provisioning" },
        { name = "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH", value = "/shared-config/grafana/dashboards/clearledger-operations-slos.json" },
      ]
      secrets = [
        { name = "GF_SECURITY_ADMIN_USER", valueFrom = "${var.grafana_secret_arn}:admin_user::" },
        { name = "GF_SECURITY_ADMIN_PASSWORD", valueFrom = "${var.grafana_secret_arn}:admin_password::" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.service["observability"].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "grafana"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "observability" {
  name            = "${local.name_prefix}-observability"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.observability.arn
  desired_count   = 1

  capacity_provider_strategy {
    capacity_provider = local.capacity_provider
    weight            = 1
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.service_subnet_ids
    security_groups  = [var.services_security_group_id]
    assign_public_ip = var.assign_public_ip
  }

  load_balancer {
    target_group_arn = var.grafana_target_group_arn
    container_name   = "grafana"
    container_port   = 3000
  }

  service_registries {
    registry_arn = aws_service_discovery_service.internal["observability"].arn
  }

  depends_on = [
    aws_iam_role_policy_attachment.execution_base,
    aws_iam_role_policy.execution_secrets,
  ]
}
