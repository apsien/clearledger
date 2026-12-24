resource "aws_route53_zone" "clearledger" {
  name    = var.domain_name
  comment = "Delegated DNS zone for ClearLedger demo, staging, and production environments"
}

# Apex domain (clearledger.appliedaieng.com) permanently points to GitHub Pages (landing + tour)
resource "aws_route53_record" "github_pages_a" {
  zone_id = aws_route53_zone.clearledger.zone_id
  name    = var.domain_name
  type    = "A"
  ttl     = 300
  records = [
    "185.199.108.153",
    "185.199.109.153",
    "185.199.110.153",
    "185.199.111.153",
  ]
}

resource "aws_route53_record" "github_pages_aaaa" {
  zone_id = aws_route53_zone.clearledger.zone_id
  name    = var.domain_name
  type    = "AAAA"
  ttl     = 300
  records = [
    "2606:50c0:8000::153",
    "2606:50c0:8001::153",
    "2606:50c0:8002::153",
    "2606:50c0:8003::153",
  ]
}

resource "aws_secretsmanager_secret" "api_keys" {
  name        = "clearledger/shared/api-keys"
  description = "Shared model and tracing API keys populated out-of-band via scripts/aws/api-keys.sh"
}
