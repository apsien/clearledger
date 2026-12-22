output "artifacts_bucket_name" {
  value = aws_s3_bucket.artifacts.bucket
}

output "artifacts_bucket_arn" {
  value = aws_s3_bucket.artifacts.arn
}

output "exceptions_queue_name" {
  value = aws_sqs_queue.exceptions.name
}

output "exceptions_queue_arn" {
  value = aws_sqs_queue.exceptions.arn
}

output "exceptions_queue_url" {
  value = aws_sqs_queue.exceptions.url
}

output "exceptions_dlq_arn" {
  value = aws_sqs_queue.exceptions_dlq.arn
}

output "shadow_queue_name" {
  value = aws_sqs_queue.shadow.name
}

output "shadow_queue_arn" {
  value = aws_sqs_queue.shadow.arn
}

output "shadow_queue_url" {
  value = aws_sqs_queue.shadow.url
}

output "shadow_dlq_arn" {
  value = aws_sqs_queue.shadow_dlq.arn
}
