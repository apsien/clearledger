locals {
  name_prefix = "clearledger-${var.environment}"
  bucket_name = "${local.name_prefix}-artifacts-${var.account_id}"
}

resource "aws_s3_bucket" "artifacts" {
  bucket              = local.bucket_name
  object_lock_enabled = var.s3_object_lock_enabled
  force_destroy       = var.environment != "production"

  tags = {
    Name = local.bucket_name
  }
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_object_lock_configuration" "artifacts" {
  count  = var.s3_object_lock_enabled ? 1 : 0
  bucket = aws_s3_bucket.artifacts.id

  rule {
    default_retention {
      mode  = "GOVERNANCE"
      years = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.artifacts]
}

data "aws_iam_policy_document" "artifacts_tls_only" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    resources = [
      aws_s3_bucket.artifacts.arn,
      "${aws_s3_bucket.artifacts.arn}/*",
    ]

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  policy = data.aws_iam_policy_document.artifacts_tls_only.json
}

# SQS Queues & Dead-Letter Queues
resource "aws_sqs_queue" "exceptions_dlq" {
  name                      = "${local.name_prefix}-reconciliation-exceptions-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "exceptions" {
  name                       = "${local.name_prefix}-reconciliation-exceptions"
  visibility_timeout_seconds = 120
  message_retention_seconds  = 345600
  receive_wait_time_seconds  = 10
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.exceptions_dlq.arn
    maxReceiveCount     = 3
  })
}

resource "aws_sqs_queue" "shadow_dlq" {
  name                      = "${local.name_prefix}-shadow-fanout-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "shadow" {
  name                       = "${local.name_prefix}-shadow-fanout"
  visibility_timeout_seconds = 120
  message_retention_seconds  = 86400
  receive_wait_time_seconds  = 10
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.shadow_dlq.arn
    maxReceiveCount     = 3
  })
}

# CloudWatch Alarms for Dead-Letter Queues
resource "aws_cloudwatch_metric_alarm" "exceptions_dlq_non_empty" {
  alarm_name          = "${local.name_prefix}-exceptions-dlq-non-empty"
  alarm_description   = "Triggers when one or more reconciliation exception messages land in the DLQ"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  treat_missing_data  = "notBreaching"

  dimensions = {
    QueueName = aws_sqs_queue.exceptions_dlq.name
  }
}

resource "aws_cloudwatch_metric_alarm" "shadow_dlq_non_empty" {
  alarm_name          = "${local.name_prefix}-shadow-dlq-non-empty"
  alarm_description   = "Triggers when shadow-fanout messages land in the shadow DLQ"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  treat_missing_data  = "notBreaching"

  dimensions = {
    QueueName = aws_sqs_queue.shadow_dlq.name
  }
}
