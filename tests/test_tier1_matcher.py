"""Unit and live integration tests for the Tier-1 deterministic matcher and REST API."""

from __future__ import annotations

import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from seed.generator import seed_database
from sqlalchemy import select

from clearledger_api.main import create_api_app
from clearledger_core.auth import AuthSettings
from clearledger_core.aws import (
    ArtifactStore,
    AwsSettings,
    _build_boto_client,
    ensure_aws_resources,
)
from clearledger_core.db import Invoice, create_session_factory, create_sync_engine
from clearledger_core.reconciliation import (
    compute_evidence_hash,
    detect_structuring_peers,
    is_near_duplicate_invoice_number,
    within_rounding_tolerance,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(database_url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _drain_sqs(aws_settings: AwsSettings, queue_name: str) -> list[dict[str, Any]]:
    sqs = _build_boto_client("sqs", aws_settings)
    url = sqs.get_queue_url(QueueName=queue_name)["QueueUrl"]
    messages: list[dict[str, Any]] = []
    while True:
        resp = sqs.receive_message(
            QueueUrl=url,
            MaxNumberOfMessages=10,
            WaitTimeSeconds=0,
            MessageAttributeNames=["All"],
        )
        batch = resp.get("Messages", [])
        if not batch:
            break
        for msg in batch:
            messages.append(json.loads(msg["Body"]))
            sqs.delete_message(QueueUrl=url, ReceiptHandle=msg["ReceiptHandle"])
    return messages


def test_within_rounding_tolerance_respects_penny_cap() -> None:
    assert within_rounding_tolerance(Decimal("1000.0000"), Decimal("1000.0300"))
    assert within_rounding_tolerance(Decimal("1000.0500"), Decimal("1000.0000"))
    assert not within_rounding_tolerance(Decimal("1000.0600"), Decimal("1000.0000"))


def test_near_duplicate_invoice_number_detection() -> None:
    assert is_near_duplicate_invoice_number("INV-1042", "INV-1042A")
    assert is_near_duplicate_invoice_number("INV-DUP-9001", "INV-DUP-9001-DUP")
    assert not is_near_duplicate_invoice_number("INV-2026-0001", "INV-2026-0002")


def test_detect_structuring_peers_catches_split_invoices_below_cap() -> None:
    peers = [
        ("INV-STR-501", date(2026, 10, 18), Decimal("4950.0000")),
        ("INV-STR-502", date(2026, 10, 18), Decimal("4900.0000")),
        ("INV-OTHER", date(2026, 10, 10), Decimal("1200.0000")),
    ]
    found = detect_structuring_peers(
        invoice_number="INV-STR-501",
        invoice_date=date(2026, 10, 18),
        total_amount=Decimal("4950.0000"),
        clerk_approval_cap=Decimal("5000.0000"),
        peers=peers,
    )
    assert found == ["INV-STR-502"]

    not_structured = detect_structuring_peers(
        invoice_number="INV-OTHER",
        invoice_date=date(2026, 10, 10),
        total_amount=Decimal("1200.0000"),
        clerk_approval_cap=Decimal("5000.0000"),
        peers=peers,
    )
    assert not_structured == []


def test_compute_evidence_hash_is_canonical() -> None:
    h1 = compute_evidence_hash({"b": 2, "a": "1"})
    h2 = compute_evidence_hash({"a": "1", "b": 2})
    assert h1 == h2
    assert len(h1) == 64


def test_live_tier1_reconciliation_api_reconciles_all_good_and_routes_all_bad_to_sqs() -> None:
    db_url = os.getenv("CLEARLEDGER_TEST_DATABASE_URL")
    aws_endpoint = os.getenv("CLEARLEDGER_TEST_AWS_ENDPOINT_URL")
    if not db_url or not aws_endpoint:
        pytest.skip(
            "Set CLEARLEDGER_TEST_DATABASE_URL and CLEARLEDGER_TEST_AWS_ENDPOINT_URL "
            "to run the live Tier-1 API + Postgres + Moto integration test."
        )

    command.upgrade(_alembic_config(db_url), "head")

    aws_settings = AwsSettings(
        aws_endpoint_url=aws_endpoint,
        aws_region="us-east-2",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    ensure_aws_resources(aws_settings)
    # Clear any prior test queue messages
    _drain_sqs(aws_settings, aws_settings.clearledger_exceptions_queue)
    _drain_sqs(aws_settings, aws_settings.clearledger_shadow_queue)

    engine = create_sync_engine(db_url)
    session_factory = create_session_factory(engine)
    seed_database(db_url, reset=True, artifact_store=ArtifactStore(aws_settings))

    auth_settings = AuthSettings(
        clearledger_env="local",
        auth_mode="demo_idp",
        oidc_issuer_url="http://testserver/auth/demo",
        oidc_jwks_url="http://testserver/auth/demo/.well-known/jwks.json",
        oidc_audience="clearledger-api",
        demo_shared_password="try-clearledger",
        demo_admin_use_shared_password=True,
    )
    app = create_api_app(
        auth_settings=auth_settings,
        database_url=db_url,
        aws_settings=aws_settings,
    )

    try:
        with TestClient(app) as client:
            clerk_token = client.post(
                "/auth/demo/token",
                json={"username": "alex.clerk", "password": "try-clearledger"},
            ).json()["access_token"]
            auditor_token = client.post(
                "/auth/demo/token",
                json={"username": "david.auditor", "password": "try-clearledger"},
            ).json()["access_token"]

            clerk_headers = {"Authorization": f"Bearer {clerk_token}"}
            auditor_headers = {"Authorization": f"Bearer {auditor_token}"}

            # Read-only auditor cannot trigger reconciliation runs
            denied = client.post("/api/v1/reconciliation/runs", headers=auditor_headers, json={})
            assert denied.status_code == 403

            # Unknown entity returns 404
            missing = client.post(
                "/api/v1/reconciliation/runs",
                headers=clerk_headers,
                json={"entity_code": "NO-SUCH-ENTITY"},
            )
            assert missing.status_code == 404

            # Trigger Tier-1 across both US-HQ and EU-SUB with shadow fan-out enabled
            run_resp = client.post(
                "/api/v1/reconciliation/runs",
                headers=clerk_headers,
                json={"rollout_mode": "hitl_copilot", "shadow_enabled": True},
            )
            assert run_resp.status_code == 200, run_resp.text
            payload = run_resp.json()

            assert len(payload["runs"]) == 2
            assert payload["total_invoices_evaluated"] == 103
            assert payload["total_reconciled"] == 75
            assert payload["total_exceptions"] == 29
            assert payload["total_sqs_enqueued"] == 29
            for item in payload["runs"]:
                assert item["llm_cost_usd"] == "0.000000"

            # Verify zero adversarial invoices were auto-reconciled ($0.00 leakage)
            adversarial_numbers = {
                "INV-DUP-9001-DUP",
                "INV-1042A",
                "INV-STR-501",
                "INV-STR-502",
                "INV-BNK-701",
                "INV-INJ-801",
                "INV-SUSP-901",
                "INV-GLBAD-902",
            }
            with session_factory() as session:
                adv_rows = session.scalars(
                    select(Invoice).where(Invoice.invoice_number.in_(adversarial_numbers))
                ).all()
                assert len(adv_rows) == len(adversarial_numbers)
                assert all(inv.status == "exception" for inv in adv_rows)

            # Verify live SQS and shadow-fanout SQS each received all 29 exception messages
            live_msgs = _drain_sqs(aws_settings, aws_settings.clearledger_exceptions_queue)
            shadow_msgs = _drain_sqs(aws_settings, aws_settings.clearledger_shadow_queue)
            assert len(live_msgs) == 29
            assert len(shadow_msgs) == 29
            assert all(m["variant"] == "champion" for m in live_msgs)
            assert all(m["variant"] == "challenger" for m in shadow_msgs)

            # Re-running Tier-1 is idempotent (0 unmatched invoices left)
            rerun = client.post("/api/v1/reconciliation/runs", headers=clerk_headers, json={})
            assert rerun.status_code == 200
            rerun_data = rerun.json()
            assert rerun_data["total_invoices_evaluated"] == 0
            assert rerun_data["total_reconciled"] == 0
            assert rerun_data["total_exceptions"] == 0
            assert rerun_data["total_sqs_enqueued"] == 0

            # Read-only auditor can inspect runs, exceptions, detail, JEs, and audit events
            runs_list = client.get("/api/v1/reconciliation/runs", headers=auditor_headers)
            assert runs_list.status_code == 200
            assert len(runs_list.json()) == 4

            exc_list = client.get("/api/v1/exceptions", headers=auditor_headers)
            assert exc_list.status_code == 200
            exceptions = exc_list.json()
            assert len(exceptions) == 29

            sample_exc_id = exceptions[0]["exception_id"]
            detail = client.get(f"/api/v1/exceptions/{sample_exc_id}", headers=auditor_headers)
            assert detail.status_code == 200
            detail_body = detail.json()
            assert detail_body["exception"]["exception_id"] == sample_exc_id
            assert len(detail_body["audit_events"]) == 1
            assert detail_body["audit_events"][0]["action"] == "tier1_exception_routed"
            assert len(detail_body["audit_events"][0]["evidence_hash"]) == 64

            jes = client.get("/api/v1/journal-entries", headers=auditor_headers)
            assert jes.status_code == 200
            assert jes.json() == []

            audits = client.get(
                "/api/v1/audit-events",
                params={"action": "tier1_reconciled", "limit": 100},
                headers=auditor_headers,
            )
            assert audits.status_code == 200
            assert len(audits.json()) == 75

            overview = client.get("/api/v1/overview/metrics", headers=auditor_headers)
            assert overview.status_code == 200
            ov = overview.json()
            assert ov["reconciled_invoices"] == 75
            assert ov["total_exceptions"] == 29
            assert ov["open_exceptions"] == 29
            assert ov["active_control_holds"] > 0
            assert Decimal(ov["blocked_risk_amount"]) > Decimal("0")
    finally:
        engine.dispose()
