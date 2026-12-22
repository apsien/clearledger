"""Offline validation tests for ClearLedger GitHub Actions CI/CD workflows."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

_PINNED_SHA_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}$")


def _load_workflow(filename: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS_DIR / filename).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_all_workflows_exist_parse_cleanly_and_pin_actions_to_full_40_char_shas() -> None:
    expected = {
        "ci.yml",
        "evals.yml",
        "deploy-staging.yml",
        "promote-prod.yml",
        "destroy.yml",
    }
    found = {p.name for p in WORKFLOWS_DIR.glob("*.yml")}
    assert expected.issubset(found)

    for wf_path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        wf = _load_workflow(wf_path.name)
        assert "permissions" in wf, (
            f"{wf_path.name} must define explicit least-privilege permissions"
        )
        jobs: dict[str, Any] = wf["jobs"]
        assert jobs, f"{wf_path.name} has no jobs"

        for job_name, job in jobs.items():
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses:
                    assert _PINNED_SHA_RE.match(uses), (
                        f"{wf_path.name}:{job_name} action '{uses}' must be pinned to a 40-char SHA"
                    )


def test_ci_workflow_includes_terraform_and_oidc_ecr_push() -> None:
    ci = _load_workflow("ci.yml")
    jobs = ci["jobs"]
    assert {"python", "web", "terraform", "docker", "push-images"}.issubset(jobs.keys())
    push_job = jobs["push-images"]
    assert push_job["permissions"] == {"contents": "read", "id-token": "write"}
    assert "AWS_ACCOUNT_ID" in str(push_job["if"])
    matrix_names = {entry["name"] for entry in push_job["strategy"]["matrix"]["include"]}
    assert matrix_names == {
        "clearledger-api",
        "clearledger-erp-mcp",
        "clearledger-gateway",
        "clearledger-worker",
        "clearledger-web",
        "clearledger-observability",
    }


def test_deploy_promote_and_destroy_workflows_enforce_safety_guards() -> None:
    staging_text = (WORKFLOWS_DIR / "deploy-staging.yml").read_text(encoding="utf-8")
    assert "environment: staging" in staging_text
    assert "clearledger-github-deploy" in staging_text
    assert "scripts/aws/run-ecs-task.sh staging alembic upgrade head" in staging_text
    assert "scripts/aws/smoke.sh staging" in staging_text

    promote_text = (WORKFLOWS_DIR / "promote-prod.yml").read_text(encoding="utf-8")
    assert "environment: production" in promote_text
    assert "scripts/aws/smoke.sh staging" in promote_text
    assert "scripts/aws/deploy.sh up production" in promote_text
    assert "scripts/aws/smoke.sh production" in promote_text
    # Staging SHA smoke check must run BEFORE production deploy
    assert promote_text.index("scripts/aws/smoke.sh staging") < promote_text.index(
        "scripts/aws/deploy.sh up production"
    )

    destroy_text = (WORKFLOWS_DIR / "destroy.yml").read_text(encoding="utf-8")
    assert 'EXPECTED="destroy-${{ inputs.environment }}"' in destroy_text
    assert "scripts/aws/deploy.sh down" in destroy_text
