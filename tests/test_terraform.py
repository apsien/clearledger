"""Offline validation tests for ClearLedger Terraform modules, profiles, and AWS scripts."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
TF_DIR = REPO_ROOT / "infra" / "terraform"
ENV_PROFILES = TF_DIR / "environments"
AWS_SCRIPTS = REPO_ROOT / "scripts" / "aws"


def test_terraform_versions_pin_providers_and_native_s3_lockfile() -> None:
    for root in ("shared", "env"):
        text = (TF_DIR / root / "versions.tf").read_text(encoding="utf-8")
        assert 'required_version = ">= 1.10.0"' in text
        assert 'version = "= 6.75.0"' in text
        assert 'version = "= 3.9.1"' in text
        assert "use_lockfile = true" in text
        assert "dynamodb_table" not in text


def test_terraform_security_and_architecture_invariants() -> None:
    # 1. Scoped github-deploy role: zero PowerUserAccess policy attachment, reuses OIDC provider
    oidc_tf = (TF_DIR / "shared" / "github_oidc.tf").read_text(encoding="utf-8")
    oidc_non_comments = "\n".join(
        line for line in oidc_tf.splitlines() if not line.lstrip().startswith("#")
    )
    assert "PowerUserAccess" not in oidc_non_comments
    assert "clearledger-github-push" in oidc_tf
    assert "clearledger-github-deploy" in oidc_tf
    assert "clearledger-demo-*" in oidc_tf
    assert "clearledger-staging-*" in oidc_tf
    assert "clearledger-production-*" in oidc_tf

    # 2. Free S3 VPC Gateway Endpoint in network module
    net_tf = (TF_DIR / "modules" / "network" / "main.tf").read_text(encoding="utf-8")
    assert 'resource "aws_vpc_endpoint" "s3"' in net_tf
    assert 'vpc_endpoint_type = "Gateway"' in net_tf

    # 3. Edge enforces X-Origin-Verify secret header + 403 default block
    edge_tf = (TF_DIR / "modules" / "edge" / "main.tf").read_text(encoding="utf-8")
    assert 'http_header_name = "X-Origin-Verify"' in edge_tf
    assert 'name  = "X-Origin-Verify"' in edge_tf
    assert 'status_code  = "403"' in edge_tf

    # 4. Production OIDC guard in env/main.tf
    env_main = (TF_DIR / "env" / "main.tf").read_text(encoding="utf-8")
    assert 'check "production_requires_oidc"' in env_main

    # 5. Only gateway task IAM policy grants Bedrock InvokeModel
    iam_tf = (TF_DIR / "modules" / "compute" / "iam.tf").read_text(encoding="utf-8")
    assert iam_tf.count("bedrock:InvokeModel") == 2  # InvokeModel + InvokeModelWithResponseStream

    # 6. Apex domain points persistently to GitHub Pages in shared DNS
    shared_dns = (TF_DIR / "shared" / "dns_and_secrets.tf").read_text(encoding="utf-8")
    assert "185.199.108.153" in shared_dns
    assert "2606:50c0:8000::153" in shared_dns


def test_environment_profiles_enforce_expected_tiers_and_guards() -> None:
    demo = (ENV_PROFILES / "demo.tfvars").read_text(encoding="utf-8")
    assert 'environment = "demo"' in demo
    assert "use_fargate_spot                 = true" in demo
    assert "demo_admin_uses_shared_password  = true" in demo
    assert "grafana_anonymous_viewer_enabled = true" in demo
    assert "clearledger.appliedaieng.com" in demo
    assert "demo.clearledger.appliedaieng.com" in demo

    staging = (ENV_PROFILES / "staging.tfvars").read_text(encoding="utf-8")
    assert 'environment = "staging"' in staging
    assert "use_fargate_spot                 = false" in staging
    assert "demo_admin_uses_shared_password  = false" in staging
    assert "grafana_anonymous_viewer_enabled = false" in staging

    prod = (ENV_PROFILES / "production.tfvars").read_text(encoding="utf-8")
    assert 'environment = "production"' in prod
    assert "enable_nat_gateway               = true" in prod
    assert "use_private_subnets_for_services = true" in prod
    assert "db_multi_az              = true" in prod
    assert "db_backup_retention_days = 7" in prod
    assert "redis_num_nodes = 2" in prod
    assert "api_desired_count     = 2" in prod
    assert "gateway_desired_count = 2" in prod
    assert "web_desired_count     = 2" in prod
    assert "s3_object_lock_enabled = true" in prod
    assert 'auth_mode                        = "oidc"' in prod
    assert "demo_admin_uses_shared_password  = false" in prod
    assert "grafana_anonymous_viewer_enabled = false" in prod


def test_aws_helper_scripts_pass_bash_syntax_check() -> None:
    scripts = sorted(AWS_SCRIPTS.glob("*.sh"))
    assert len(scripts) == 5
    for script in scripts:
        proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        assert proc.returncode == 0, f"{script.name}: {proc.stderr}"


def test_observability_ecs_config_rewriter_maps_to_localhost(tmp_path: Path) -> None:
    import importlib.util

    script_path = REPO_ROOT / "infra" / "observability" / "prepare-ecs-config.py"
    spec = importlib.util.spec_from_file_location("prepare_ecs_config", script_path)
    assert spec is not None and spec.loader is not None
    mod: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    mod.SRC = REPO_ROOT / "infra" / "observability"
    mod.DST = tmp_path / "shared-config"
    mod.main()

    otel_out = (mod.DST / "otel-collector.yaml").read_text(encoding="utf-8")
    assert "127.0.0.1:4327" in otel_out
    assert "0.0.0.0:4317" in otel_out
    assert "0.0.0.0:4318" in otel_out
    assert "http://127.0.0.1:3100/otlp" in otel_out
    assert "tempo:4317" not in otel_out

    tempo_out = (mod.DST / "tempo-config.yaml").read_text(encoding="utf-8")
    assert "127.0.0.1:4327" in tempo_out
    assert "127.0.0.1:4328" in tempo_out
    assert "0.0.0.0:4317" not in tempo_out

    prom_out = (mod.DST / "prometheus.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:9093" in prom_out
    assert "127.0.0.1:8889" in prom_out
    assert "/shared-config/alerts.yml" in prom_out

    dash_prov = (mod.DST / "grafana" / "provisioning" / "dashboards" / "dashboards.yaml").read_text(
        encoding="utf-8"
    )
    assert "/shared-config/grafana/dashboards" in dash_prov
