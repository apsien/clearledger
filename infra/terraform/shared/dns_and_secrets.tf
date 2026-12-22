resource "aws_route53_zone" "clearledger" {
  name    = var.domain_name
  comment = "Delegated DNS zone for ClearLedger demo, staging, and production environments"
}

resource "aws_secretsmanager_secret" "api_keys" {
  name        = "clearledger/shared/api-keys"
  description = "Shared model and tracing API keys populated out-of-band via scripts/aws/api-keys.sh"
}
