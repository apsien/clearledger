locals {
  services              = toset(["api", "erp-mcp", "gateway", "worker", "web", "observability"])
  services_with_secrets = toset(["api", "erp-mcp", "gateway", "worker", "observability"])

  # Exact Secrets Manager ARNs each service's execution role is allowed to read
  execution_secret_arns = {
    api = compact([
      var.db_secret_arn,
      var.internal_keys_secret_arn,
      var.demo_users_secret_arn,
    ])
    erp-mcp = [
      var.db_secret_arn,
      var.internal_keys_secret_arn,
    ]
    gateway = [
      var.internal_keys_secret_arn,
      var.shared_api_keys_secret_arn,
    ]
    worker = [
      var.db_secret_arn,
      var.internal_keys_secret_arn,
    ]
    observability = [var.grafana_secret_arn]
  }
}

data "aws_iam_policy_document" "ecs_task_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "execution" {
  for_each           = local.services
  name               = "clearledger-${var.environment}-${each.value}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_task_assume.json
}

resource "aws_iam_role_policy_attachment" "execution_base" {
  for_each   = aws_iam_role.execution
  role       = each.value.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "execution_secrets" {
  for_each = local.services_with_secrets

  statement {
    sid       = "ReadAssignedSecrets"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = local.execution_secret_arns[each.key]
  }
}

resource "aws_iam_role_policy" "execution_secrets" {
  for_each = local.services_with_secrets
  name     = "read-secrets"
  role     = aws_iam_role.execution[each.key].id
  policy   = data.aws_iam_policy_document.execution_secrets[each.key].json
}

resource "aws_iam_role" "task" {
  for_each           = local.services
  name               = "clearledger-${var.environment}-${each.value}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_task_assume.json
}

# API task role: S3 artifact read/write + SQS send only
data "aws_iam_policy_document" "task_api" {
  statement {
    sid    = "ReadWriteEnvArtifacts"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:ListBucket",
    ]
    resources = [
      var.artifacts_bucket_arn,
      "${var.artifacts_bucket_arn}/*",
    ]
  }

  statement {
    sid    = "PublishEnvQueues"
    effect = "Allow"
    actions = [
      "sqs:GetQueueUrl",
      "sqs:GetQueueAttributes",
      "sqs:SendMessage",
    ]
    resources = [
      var.exceptions_queue_arn,
      var.shadow_queue_arn,
    ]
  }
}

resource "aws_iam_role_policy" "task_api" {
  name   = "task"
  role   = aws_iam_role.task["api"].id
  policy = data.aws_iam_policy_document.task_api.json
}

# ERP MCP task role: read-only S3 remittance & invoice PDF access
data "aws_iam_policy_document" "task_erp_mcp" {
  statement {
    sid    = "ReadEnvArtifacts"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:ListBucket",
    ]
    resources = [
      var.artifacts_bucket_arn,
      "${var.artifacts_bucket_arn}/*",
    ]
  }
}

resource "aws_iam_role_policy" "task_erp_mcp" {
  name   = "task"
  role   = aws_iam_role.task["erp-mcp"].id
  policy = data.aws_iam_policy_document.task_erp_mcp.json
}

# Worker task role: S3 SOX bundle read/write + SQS consume/delete + DLQ depth inspect
data "aws_iam_policy_document" "task_worker" {
  statement {
    sid    = "ReadWriteSoxBundles"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:ListBucket",
    ]
    resources = [
      var.artifacts_bucket_arn,
      "${var.artifacts_bucket_arn}/*",
    ]
  }

  statement {
    sid    = "ConsumeEnvQueues"
    effect = "Allow"
    actions = [
      "sqs:ChangeMessageVisibility",
      "sqs:DeleteMessage",
      "sqs:GetQueueAttributes",
      "sqs:GetQueueUrl",
      "sqs:ReceiveMessage",
    ]
    resources = [
      var.exceptions_queue_arn,
      var.exceptions_dlq_arn,
      var.shadow_queue_arn,
      var.shadow_dlq_arn,
    ]
  }
}

resource "aws_iam_role_policy" "task_worker" {
  name   = "task"
  role   = aws_iam_role.task["worker"].id
  policy = data.aws_iam_policy_document.task_worker.json
}

# Gateway task role: ONLY service allowed to invoke AWS Bedrock models
data "aws_iam_policy_document" "task_gateway" {
  statement {
    sid    = "InvokeBedrockFailoverModels"
    effect = "Allow"
    actions = [
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
    ]
    resources = [
      "arn:aws:bedrock:*::foundation-model/anthropic.claude-*",
      "arn:aws:bedrock:*::foundation-model/amazon.titan-embed-text-v2:0",
      "arn:aws:bedrock:*:*:inference-profile/us.anthropic.claude-*",
    ]
  }
}

resource "aws_iam_role_policy" "task_gateway" {
  name   = "task"
  role   = aws_iam_role.task["gateway"].id
  policy = data.aws_iam_policy_document.task_gateway.json
}
