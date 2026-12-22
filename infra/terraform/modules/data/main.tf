locals {
  name_prefix = "clearledger-${var.environment}"
}

resource "aws_db_subnet_group" "postgres" {
  name       = "${local.name_prefix}-pg"
  subnet_ids = var.private_subnet_ids

  tags = {
    Name = "${local.name_prefix}-pg"
  }
}

resource "aws_db_parameter_group" "postgres17" {
  name   = "${local.name_prefix}-pg17"
  family = "postgres17"

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
}

resource "aws_db_instance" "postgres" {
  identifier                 = local.name_prefix
  engine                     = "postgres"
  engine_version             = "17"
  instance_class             = var.db_instance_class
  allocated_storage          = 20
  max_allocated_storage      = 100
  storage_type               = "gp3"
  storage_encrypted          = true
  db_name                    = "clearledger"
  username                   = var.db_username
  password                   = var.db_password
  db_subnet_group_name       = aws_db_subnet_group.postgres.name
  vpc_security_group_ids     = [var.data_security_group_id]
  parameter_group_name       = aws_db_parameter_group.postgres17.name
  publicly_accessible        = false
  multi_az                   = var.db_multi_az
  backup_retention_period    = var.db_backup_retention_days
  auto_minor_version_upgrade = true
  copy_tags_to_snapshot      = true
  skip_final_snapshot        = var.environment != "production"
  final_snapshot_identifier  = var.environment == "production" ? "${local.name_prefix}-final" : null
  deletion_protection        = false
  apply_immediately          = true

  tags = {
    Name = local.name_prefix
  }
}

resource "aws_elasticache_subnet_group" "redis" {
  name       = "${local.name_prefix}-redis"
  subnet_ids = var.private_subnet_ids
}

resource "aws_elasticache_replication_group" "redis" {
  replication_group_id       = local.name_prefix
  description                = "ClearLedger Redis for gateway circuit breaker, rate limits, and spend caps"
  engine                     = "redis"
  engine_version             = "7.1"
  node_type                  = var.redis_node_type
  num_cache_clusters         = var.redis_num_nodes
  automatic_failover_enabled = var.redis_num_nodes > 1
  multi_az_enabled           = var.redis_num_nodes > 1
  subnet_group_name          = aws_elasticache_subnet_group.redis.name
  security_group_ids         = [var.data_security_group_id]
  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
  port                       = 6379

  tags = {
    Name = local.name_prefix
  }
}
