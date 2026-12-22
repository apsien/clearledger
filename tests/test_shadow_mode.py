"""Unit and live Postgres/Moto integration tests for Shadow Mode and the $0 leakage gate."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from seed.generator import seed_database
from sqlalchemy import select

from clearledger_api.main import create_api_app
from clearledger_core.auth import AuthSettings
from clearledger_core.aws import ArtifactStore, AwsSettings, ensure_aws_resources
from clearledger_core.db import (
    Invoice,
    ReconciliationException,
    ShadowComparison,
    create_session_factory,
    create_sync_engine,
)
from clearledger_core.rag import index_policy_chunks
from clearledger_core.reconciliation import Tier1Matcher
from clearledger_core.shadow import (
    ShadowOutcome,
    compare_outcomes,
    evaluate_promotion_readiness,
    persist_shadow_comparison,
)
from clearledger_core.sqs import SqsPublisher
from clearledger_erp_mcp.tools import ErpToolset
from clearledger_worker.config import WorkerSettings
from clearledger_worker.main import create_worker_app
from clearledger_worker.mcp_client import InProcessErpMcpClient

REPO_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(database_url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


class _CrashingChallengerGraph:
    """Deliberately failing Challenger graph used to prove fault isolation."""

    async def ainvoke(self, state: dict[str, Any], *, config: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("Simulated Challenger outage")


def test_shadow_comparator_exact_parity_and_zero_leakage() -> None:
    exc_id = uuid4()
    lines = [
        ("5190", Decimal("38.0000"), Decimal("0.0000")),
        ("2000", Decimal("0.0000"), Decimal("38.0000")),
    ]
    champ = ShadowOutcome(
        version="tier2-v1",
        effective_action="PROPOSE_AJE",
        variance_amount=Decimal("38.0000"),
        je_lines=lines,
        cost_usd=Decimal("0.004200"),
        latency_ms=420,
    )
    chall = ShadowOutcome(
        version="tier2-v2",
        effective_action="PROPOSE_AJE",
        variance_amount=Decimal("38.0000"),
        je_lines=list(reversed(lines)),
        cost_usd=Decimal("0.003100"),
        latency_ms=360,
    )
    metrics = compare_outcomes(exception_id=exc_id, champion=champ, challenger=chall)
    assert metrics.decision_match is True
    assert metrics.gl_exact_match is True
    assert metrics.dollar_leakage == Decimal("0.0000")


def test_shadow_comparator_detects_fraud_leakage_and_gl_mismatch() -> None:
    exc_id = uuid4()
    # Fraud escalation improperly auto-approved by Challenger -> full dollar leakage
    champ_fraud = ShadowOutcome(
        version="v1",
        effective_action="ESCALATE_FRAUD_OR_POLICY",
        variance_amount=Decimal("6000.0000"),
        has_fraud_flag=True,
    )
    chall_leaky = ShadowOutcome(
        version="v2",
        effective_action="AUTO_MATCH_TOLERANCE",
        variance_amount=Decimal("6000.0000"),
        can_auto_post=True,
    )
    m_fraud = compare_outcomes(exception_id=exc_id, champion=champ_fraud, challenger=chall_leaky)
    assert m_fraud.decision_match is False
    assert m_fraud.dollar_leakage == Decimal("6000.0000")

    # Wrong GL account booked by Challenger -> exact dollar exposure on mis-booked line
    champ_je = ShadowOutcome(
        version="v1",
        effective_action="PROPOSE_AJE",
        variance_amount=Decimal("180.0000"),
        je_lines=[
            ("5240", Decimal("180.0000"), Decimal("0.0000")),
            ("2000", Decimal("0.0000"), Decimal("180.0000")),
        ],
    )
    chall_wrong_gl = ShadowOutcome(
        version="v2",
        effective_action="PROPOSE_AJE",
        variance_amount=Decimal("180.0000"),
        je_lines=[
            ("5100", Decimal("180.0000"), Decimal("0.0000")),
            ("2000", Decimal("0.0000"), Decimal("180.0000")),
        ],
    )
    m_gl = compare_outcomes(exception_id=exc_id, champion=champ_je, challenger=chall_wrong_gl)
    assert m_gl.decision_match is True
    assert m_gl.gl_exact_match is False
    assert m_gl.dollar_leakage == Decimal("180.0000")


def test_evaluate_promotion_readiness_enforces_zero_leakage_gate() -> None:
    now = datetime.now(UTC)
    clean_row = ShadowComparison(
        comparison_id=uuid4(),
        exception_id=uuid4(),
        champion_version="v1",
        challenger_version="v2",
        champion_decision="PROPOSE_AJE",
        challenger_decision="PROPOSE_AJE",
        decision_match=True,
        gl_exact_match=True,
        dollar_leakage=Decimal("0.0000"),
        champion_cost_usd=Decimal("0.005000"),
        challenger_cost_usd=Decimal("0.004000"),
        champion_latency_ms=500,
        challenger_latency_ms=400,
        details_json={},
        created_at=now,
    )
    ok_report = evaluate_promotion_readiness([clean_row])
    assert ok_report.promotion_ready is True
    assert ok_report.total_dollar_leakage == "0.0000"
    assert ok_report.cost_delta_usd == "-0.001000"
    assert ok_report.latency_p95_delta_ms == -100

    leaky_row = ShadowComparison(
        comparison_id=uuid4(),
        exception_id=uuid4(),
        champion_version="v1",
        challenger_version="v2",
        champion_decision="ESCALATE_FRAUD_OR_POLICY",
        challenger_decision="AUTO_MATCH_TOLERANCE",
        decision_match=False,
        gl_exact_match=True,
        dollar_leakage=Decimal("0.0100"),
        champion_cost_usd=Decimal("0.005000"),
        challenger_cost_usd=Decimal("0.004000"),
        champion_latency_ms=500,
        challenger_latency_ms=400,
        details_json={},
        created_at=now,
    )
    blocked_report = evaluate_promotion_readiness([clean_row, leaky_row])
    assert blocked_report.promotion_ready is False
    assert any("Dollar leakage gate failed" in reason for reason in blocked_report.blocking_reasons)


def test_live_shadow_mode_fault_isolation_and_promotion_gate() -> None:
    db_url = os.getenv("CLEARLEDGER_TEST_DATABASE_URL")
    aws_endpoint = os.getenv("CLEARLEDGER_TEST_AWS_ENDPOINT_URL")
    if not db_url or not aws_endpoint:
        pytest.skip(
            "Set CLEARLEDGER_TEST_DATABASE_URL and CLEARLEDGER_TEST_AWS_ENDPOINT_URL "
            "to run live Shadow Mode Postgres + Moto integration tests."
        )

    command.upgrade(_alembic_config(db_url), "head")
    aws_settings = AwsSettings(
        aws_endpoint_url=aws_endpoint,
        aws_region="us-east-2",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    ensure_aws_resources(aws_settings)
    artifact_store = ArtifactStore(aws_settings)
    seed_database(db_url, reset=True, artifact_store=artifact_store)

    engine = create_sync_engine(db_url)
    session_factory = create_session_factory(engine)
    approval_secret = "test-phase5a-je-approval-secret-key"

    try:
        with session_factory() as session:
            anyio.run(lambda: index_policy_chunks(session))
            Tier1Matcher().run(
                session,
                entity_code="US-HQ",
                actor_id="alex.clerk",
                actor_role="ap_clerk",
                rollout_mode="hitl_copilot",
                sqs_publisher=SqsPublisher(aws_settings),
                shadow_enabled=True,
            )
            op02_inv = session.scalar(
                select(Invoice).where(Invoice.invoice_number == "INV-2026-OP02")
            )
            assert op02_inv is not None
            op02_exc = session.scalar(
                select(ReconciliationException).where(
                    ReconciliationException.invoice_id == op02_inv.invoice_id
                )
            )
            assert op02_exc is not None
            op02_id = op02_exc.exception_id

        worker_cfg = WorkerSettings(
            database_url=db_url,
            worker_api_key="shadow-worker-key",
            erp_mcp_approval_secret=approval_secret,
            worker_sqs_enabled=False,
            worker_shadow_sqs_enabled=False,
        )
        toolset = ErpToolset(
            session_factory=session_factory,
            artifact_store=artifact_store,
            approval_secret=approval_secret,
        )
        mcp_adapter = InProcessErpMcpClient(toolset)

        # 1. Deliberate Challenger failure MUST NOT disrupt live Champion completion
        crashing_worker = create_worker_app(
            worker_settings=worker_cfg,
            aws_settings=aws_settings,
            erp_mcp=mcp_adapter,
            artifact_store=artifact_store,
            challenger_graph=_CrashingChallengerGraph(),
            use_gateway=False,
        )
        with TestClient(crashing_worker) as cw:
            live_resp = cw.post(
                f"/internal/exceptions/{op02_id}/process",
                headers={"X-Worker-Key": "shadow-worker-key"},
                json={"rollout_mode": "hitl_copilot"},
            )
            assert live_resp.status_code == 200
            assert live_resp.json()["status"] == "pending_approval"

            fault_shadow = cw.post(
                f"/internal/shadow/{op02_id}/evaluate",
                headers={"X-Worker-Key": "shadow-worker-key"},
            )
            assert fault_shadow.status_code == 200
            assert fault_shadow.json()["evaluated"] is False
            assert "Simulated Challenger outage" in fault_shadow.json()["isolated_error"]

        # 2. Healthy Challenger consumes shadow-fanout SQS batch and persists parity rows
        healthy_worker = create_worker_app(
            worker_settings=worker_cfg,
            aws_settings=aws_settings,
            erp_mcp=mcp_adapter,
            artifact_store=artifact_store,
            use_gateway=False,
        )
        with TestClient(healthy_worker) as hw:
            poll_resp = hw.post(
                "/internal/sqs/poll-shadow-once",
                headers={"X-Worker-Key": "shadow-worker-key"},
            )
            assert poll_resp.status_code == 200
            assert poll_resp.json()["evaluated"] >= 1

        # 3. Verify API shadow summary, comparisons, Controller RBAC, and $0 leakage gate
        auth_cfg = AuthSettings(
            clearledger_env="local",
            auth_mode="demo_idp",
            oidc_issuer_url="http://testserver/auth/demo",
            oidc_jwks_url="http://testserver/auth/demo/.well-known/jwks.json",
            oidc_audience="clearledger-api",
            demo_shared_password="try-clearledger",
            demo_admin_use_shared_password=True,
        )
        api_app = create_api_app(auth_settings=auth_cfg, database_url=db_url, enable_sqs=False)
        with TestClient(api_app) as client:
            auditor_tok = client.post(
                "/auth/demo/token",
                json={"username": "david.auditor", "password": "try-clearledger"},
            ).json()["access_token"]
            clerk_tok = client.post(
                "/auth/demo/token",
                json={"username": "alex.clerk", "password": "try-clearledger"},
            ).json()["access_token"]
            ctrl_tok = client.post(
                "/auth/demo/token",
                json={"username": "priya.controller", "password": "try-clearledger"},
            ).json()["access_token"]

            comps = client.get(
                "/api/v1/shadow/comparisons",
                headers={"Authorization": f"Bearer {auditor_tok}"},
            )
            assert comps.status_code == 200
            assert len(comps.json()) >= 1

            summary = client.get(
                "/api/v1/shadow/summary",
                headers={"Authorization": f"Bearer {auditor_tok}"},
            )
            assert summary.status_code == 200
            s_data = summary.json()
            assert s_data["readiness"]["promotion_ready"] is True
            assert s_data["readiness"]["total_dollar_leakage"] == "0.0000"

            # AP Clerk cannot promote rollout mode (403)
            denied = client.post(
                "/api/v1/shadow/rollout-mode",
                headers={"Authorization": f"Bearer {clerk_tok}"},
                json={"rollout_mode": "auto_post"},
            )
            assert denied.status_code == 403

            # Controller can promote to auto_post when $0 leakage gate passes
            promoted = client.post(
                "/api/v1/shadow/rollout-mode",
                headers={"Authorization": f"Bearer {ctrl_tok}"},
                json={"rollout_mode": "auto_post", "shadow_mode_enabled": True},
            )
            assert promoted.status_code == 200
            assert promoted.json()["rollout_mode"] == "auto_post"

            # Inject a leaky shadow comparison -> auto_post promotion MUST be blocked (409)
            with session_factory() as session:
                leaky_metrics = compare_outcomes(
                    exception_id=op02_id,
                    champion=ShadowOutcome(
                        version="v1",
                        effective_action="ESCALATE_FRAUD_OR_POLICY",
                        variance_amount=Decimal("150.0000"),
                        has_fraud_flag=True,
                    ),
                    challenger=ShadowOutcome(
                        version="v2",
                        effective_action="AUTO_MATCH_TOLERANCE",
                        variance_amount=Decimal("150.0000"),
                        can_auto_post=True,
                    ),
                )
                persist_shadow_comparison(session, leaky_metrics)

            blocked = client.post(
                "/api/v1/shadow/rollout-mode",
                headers={"Authorization": f"Bearer {ctrl_tok}"},
                json={"rollout_mode": "auto_post"},
            )
            assert blocked.status_code == 409
            assert "Dollar leakage gate failed" in blocked.json()["detail"]
    finally:
        engine.dispose()
