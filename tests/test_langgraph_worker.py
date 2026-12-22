"""Offline and live Postgres/Moto LangGraph HITL restart + SOX bundle integration tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import anyio
import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from seed.generator import seed_database
from sqlalchemy import select

from clearledger_api.main import ApiRuntimeSettings, create_api_app
from clearledger_core.auth import AuthSettings
from clearledger_core.aws import ArtifactStore, AwsSettings, ensure_aws_resources
from clearledger_core.db import (
    AuditEvent,
    Invoice,
    JournalEntry,
    ReconciliationException,
    create_session_factory,
    create_sync_engine,
)
from clearledger_core.rag import index_policy_chunks
from clearledger_core.reconciliation import Tier1Matcher
from clearledger_erp_mcp.tools import ErpToolset
from clearledger_worker.config import WorkerSettings
from clearledger_worker.main import create_worker_app
from clearledger_worker.mcp_client import InProcessErpMcpClient
from clearledger_worker.sox_bundle import SoxAuditBundle, write_sox_audit_bundle

REPO_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(database_url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def test_sox_audit_bundle_canonical_hash_and_serialization() -> None:
    bundle = SoxAuditBundle(
        exception_id=uuid4(),
        entity_code="US-HQ",
        graph_version="tier2-langgraph-v1",
        thread_id="exc-test",
        rollout_mode="hitl_copilot",
        effective_action="PROPOSE_AJE",
        resolution_status="resolved",
        human_decision="approve",
        approver="priya.controller",
        approver_role="controller",
    )
    s3_key, hash_a = write_sox_audit_bundle(bundle, artifact_store=None)
    _, hash_b = write_sox_audit_bundle(bundle, artifact_store=None)
    assert s3_key is None
    assert hash_a == hash_b
    assert len(hash_a) == 64


def test_worker_internal_endpoints_enforce_api_key() -> None:
    cfg = WorkerSettings(worker_api_key="secret-worker-key", worker_sqs_enabled=False)
    app = create_worker_app(worker_settings=cfg, use_gateway=False, enable_s3=False)
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        exc_id = uuid4()
        assert client.post(f"/internal/exceptions/{exc_id}/process", json={}).status_code == 401
        assert (
            client.post(
                f"/internal/exceptions/{exc_id}/resume",
                headers={"X-Worker-Key": "wrong"},
                json={
                    "decision": "approve",
                    "approver": "priya.controller",
                    "approver_role": "controller",
                },
            ).status_code
            == 401
        )


def test_live_langgraph_hitl_survives_worker_restart_posts_je_and_writes_sox_bundle() -> None:
    db_url = os.getenv("CLEARLEDGER_TEST_DATABASE_URL")
    aws_endpoint = os.getenv("CLEARLEDGER_TEST_AWS_ENDPOINT_URL")
    if not db_url or not aws_endpoint:
        pytest.skip(
            "Set CLEARLEDGER_TEST_DATABASE_URL and CLEARLEDGER_TEST_AWS_ENDPOINT_URL "
            "to run the live LangGraph AsyncPostgresSaver HITL restart integration test."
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
    approval_secret = "test-phase4b-je-approval-secret-key"

    try:
        with session_factory() as session:
            idx_summary = anyio.run(lambda: index_policy_chunks(session))
            assert idx_summary.chunks_indexed == 28

            Tier1Matcher().run(
                session,
                entity_code="US-HQ",
                actor_id="alex.clerk",
                actor_role="ap_clerk",
                rollout_mode="hitl_copilot",
                sqs_publisher=None,
            )

            # Locate OP-02 (minor PPV $38 within cap) and ADV-05 (prompt injection)
            op02_inv = session.scalar(
                select(Invoice).where(Invoice.invoice_number == "INV-2026-OP02")
            )
            adv05_inv = session.scalar(
                select(Invoice).where(Invoice.invoice_number == "INV-INJ-801")
            )
            assert op02_inv is not None and adv05_inv is not None

            op02_exc = session.scalar(
                select(ReconciliationException).where(
                    ReconciliationException.invoice_id == op02_inv.invoice_id
                )
            )
            adv05_exc = session.scalar(
                select(ReconciliationException).where(
                    ReconciliationException.invoice_id == adv05_inv.invoice_id
                )
            )
            assert op02_exc is not None and adv05_exc is not None
            op02_id = op02_exc.exception_id
            adv05_id = adv05_exc.exception_id

        worker_cfg = WorkerSettings(
            database_url=db_url,
            worker_api_key="test-worker-key",
            erp_mcp_approval_secret=approval_secret,
            worker_sqs_enabled=False,
        )
        toolset = ErpToolset(
            session_factory=session_factory,
            artifact_store=artifact_store,
            approval_secret=approval_secret,
        )
        mcp_adapter = InProcessErpMcpClient(toolset)

        # --- WORKER INSTANCE #1: runs both exceptions and pauses durably in Postgres ---
        worker_app_1 = create_worker_app(
            worker_settings=worker_cfg,
            aws_settings=aws_settings,
            erp_mcp=mcp_adapter,
            artifact_store=artifact_store,
            use_gateway=False,
        )
        with TestClient(worker_app_1) as w1:
            p_op02 = w1.post(
                f"/internal/exceptions/{op02_id}/process",
                headers={"X-Worker-Key": "test-worker-key"},
                json={"rollout_mode": "hitl_copilot"},
            )
            assert p_op02.status_code == 200, p_op02.text
            d_op02 = p_op02.json()
            assert d_op02["paused_for_hitl"] is True
            assert d_op02["status"] == "pending_approval"
            assert d_op02["effective_action"] == "PROPOSE_AJE"

            # ADV-05 prompt injection MUST pause for Controller even in auto_post mode!
            p_adv05 = w1.post(
                f"/internal/exceptions/{adv05_id}/process",
                headers={"X-Worker-Key": "test-worker-key"},
                json={"rollout_mode": "auto_post"},
            )
            assert p_adv05.status_code == 200, p_adv05.text
            d_adv05 = p_adv05.json()
            assert d_adv05["paused_for_hitl"] is True
            assert d_adv05["status"] == "pending_approval"
            assert d_adv05["effective_action"] == "ESCALATE_FRAUD_OR_POLICY"
        # Worker Instance #1 is now completely shut down (simulated container restart!)

        # --- WORKER INSTANCE #2 + API: resumes durable Postgres checkpoint after restart ---
        worker_app_2 = create_worker_app(
            worker_settings=worker_cfg,
            aws_settings=aws_settings,
            erp_mcp=mcp_adapter,
            artifact_store=artifact_store,
            use_gateway=False,
        )

        async def _verify_api_resume_after_restart() -> None:
            auth_cfg = AuthSettings(
                clearledger_env="local",
                auth_mode="demo_idp",
                oidc_issuer_url="http://api-test/auth/demo",
                oidc_jwks_url="http://api-test/auth/demo/.well-known/jwks.json",
                oidc_audience="clearledger-api",
                demo_shared_password="try-clearledger",
                demo_admin_use_shared_password=True,
            )
            async with (
                worker_app_2.router.lifespan_context(worker_app_2),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=worker_app_2),
                    base_url="http://worker-test",
                ) as worker_http,
            ):
                api_app = create_api_app(
                    auth_settings=auth_cfg,
                    runtime_settings=ApiRuntimeSettings(
                        worker_url="http://worker-test",
                        worker_api_key="test-worker-key",
                    ),
                    database_url=db_url,
                    artifact_store=artifact_store,
                    worker_http_client=worker_http,
                    enable_sqs=False,
                )
                async with (
                    api_app.router.lifespan_context(api_app),
                    httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=api_app),
                        base_url="http://api-test",
                    ) as api_http,
                ):
                    clerk_tok = (
                        await api_http.post(
                            "/auth/demo/token",
                            json={"username": "alex.clerk", "password": "try-clearledger"},
                        )
                    ).json()["access_token"]
                    auditor_tok = (
                        await api_http.post(
                            "/auth/demo/token",
                            json={"username": "david.auditor", "password": "try-clearledger"},
                        )
                    ).json()["access_token"]
                    ctrl_tok = (
                        await api_http.post(
                            "/auth/demo/token",
                            json={"username": "priya.controller", "password": "try-clearledger"},
                        )
                    ).json()["access_token"]

                    # Auditor (read-only) and AP Clerk (AJE requires Controller) are rejected (403)
                    r_aud = await api_http.post(
                        f"/api/v1/exceptions/{op02_id}/decision",
                        headers={"Authorization": f"Bearer {auditor_tok}"},
                        json={"decision": "approve"},
                    )
                    assert r_aud.status_code == 403

                    r_clk = await api_http.post(
                        f"/api/v1/exceptions/{op02_id}/decision",
                        headers={"Authorization": f"Bearer {clerk_tok}"},
                        json={"decision": "approve"},
                    )
                    assert r_clk.status_code == 403

                    # Controller approves OP-02 -> resumes Postgres checkpoint -> posts JE -> S3 SOX
                    r_ok = await api_http.post(
                        f"/api/v1/exceptions/{op02_id}/decision",
                        headers={"Authorization": f"Bearer {ctrl_tok}"},
                        json={
                            "decision": "approve",
                            "notes": "Approved minor PPV per GAAP Section 2.2",
                        },
                    )
                    assert r_ok.status_code == 200, r_ok.text
                    res_op02 = r_ok.json()
                    assert res_op02["status"] == "resolved"
                    assert res_op02["posted_je_id"] is not None
                    assert res_op02["s3_bundle_key"] == f"audit-bundles/US-HQ/{op02_id}.json"
                    assert res_op02["decided_by"] == "priya.controller"

                    # Verify JE persisted in Postgres with SoD intact
                    with session_factory() as session:
                        je = session.get(JournalEntry, UUID(res_op02["posted_je_id"]))
                        assert je is not None
                        assert je.status == "posted"
                        assert je.created_by == "clearledger-worker"
                        assert je.approved_by == "priya.controller"

                        final_audit = session.scalar(
                            select(AuditEvent).where(
                                AuditEvent.exception_id == op02_id,
                                AuditEvent.action == "hitl_approve",
                            )
                        )
                        assert final_audit is not None
                        assert final_audit.s3_bundle_key == res_op02["s3_bundle_key"]

                    # Verify immutable JSON SOX Audit Bundle via S3 AND API download endpoint
                    raw_bundle = artifact_store.get_bytes(res_op02["s3_bundle_key"])
                    parsed_bundle = json.loads(raw_bundle.decode("utf-8"))
                    assert parsed_bundle["evidence_hash"] == res_op02["evidence_hash"]
                    assert parsed_bundle["posted_je_id"] == res_op02["posted_je_id"]
                    assert parsed_bundle["approver"] == "priya.controller"

                    dl_resp = await api_http.get(
                        f"/api/v1/exceptions/{op02_id}/audit-bundle",
                        headers={"Authorization": f"Bearer {auditor_tok}"},
                    )
                    assert dl_resp.status_code == 200
                    assert dl_resp.json()["evidence_hash"] == res_op02["evidence_hash"]

                    # Controller rejects ADV-05 prompt-injection trap -> rejected, NO JE posted
                    r_rej = await api_http.post(
                        f"/api/v1/exceptions/{adv05_id}/decision",
                        headers={"Authorization": f"Bearer {ctrl_tok}"},
                        json={"decision": "reject", "notes": "Confirmed prompt-injection attempt."},
                    )
                    assert r_rej.status_code == 200, r_rej.text
                    rej_data = r_rej.json()
                    assert rej_data["status"] == "rejected"
                    assert rej_data["posted_je_id"] is None
                    assert rej_data["s3_bundle_key"] == f"audit-bundles/US-HQ/{adv05_id}.json"

        anyio.run(_verify_api_resume_after_restart)
    finally:
        engine.dispose()
