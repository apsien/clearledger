"""Unit and live Streamable HTTP MCP client tests for services/erp-mcp."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from seed.generator import seed_database
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from clearledger_core.auth import PermissionDeniedError
from clearledger_core.aws import ArtifactStore, AwsSettings, ensure_aws_resources
from clearledger_core.db import JournalEntry
from clearledger_core.db.schemas import JournalEntryDraft, JournalEntryLineDraft
from clearledger_core.mcp_auth import mint_je_approval_token, verify_je_approval_token
from clearledger_erp_mcp.config import ErpMcpSettings
from clearledger_erp_mcp.main import create_erp_mcp_app
from clearledger_erp_mcp.server import TOOL_NAMES


def _sample_je_draft(*, period_code: str = "2026-10", gl_debit: str = "5190") -> JournalEntryDraft:
    return JournalEntryDraft(
        entity_code="US-HQ",
        period_code=period_code,
        description="Price variance adjustment within materiality cap",
        created_by="alex.clerk",
        lines=[
            JournalEntryLineDraft(
                line_number=1,
                gl_account_code=gl_debit,
                debit=Decimal("38.0000"),
                memo="Price variance",
            ),
            JournalEntryLineDraft(
                line_number=2,
                gl_account_code="2000",
                credit=Decimal("38.0000"),
                memo="AP Control offset",
            ),
        ],
    )


def test_je_approval_token_binds_payload_and_enforces_sod() -> None:
    secret = "test-approval-signing-secret-123456"
    draft = _sample_je_draft()

    # Valid Controller token verifies cleanly
    token = mint_je_approval_token(
        draft,
        approved_by="priya.controller",
        approver_role="controller",
        secret=secret,
    )
    verified = verify_je_approval_token(token, draft, secret=secret)
    assert verified.approved_by == "priya.controller"
    assert verified.approver_role == "controller"

    # Non-controller cannot mint an approval token
    with pytest.raises(PermissionDeniedError, match="Controller"):
        mint_je_approval_token(
            draft,
            approved_by="other.clerk",
            approver_role="ap_clerk",
            secret=secret,
        )

    # Creator cannot self-approve
    with pytest.raises(PermissionDeniedError, match="Segregation of duties"):
        mint_je_approval_token(
            draft,
            approved_by="alex.clerk",
            approver_role="controller",
            secret=secret,
        )

    # Altering $0.01 after approval invalidates the token payload hash
    altered = JournalEntryDraft(
        entity_code=draft.entity_code,
        period_code=draft.period_code,
        description=draft.description,
        created_by=draft.created_by,
        lines=[
            JournalEntryLineDraft(
                line_number=1,
                gl_account_code="5190",
                debit=Decimal("38.0100"),
                memo="Price variance",
            ),
            JournalEntryLineDraft(
                line_number=2,
                gl_account_code="2000",
                credit=Decimal("38.0100"),
                memo="AP Control offset",
            ),
        ],
    )
    with pytest.raises(PermissionDeniedError, match="hash mismatch"):
        verify_je_approval_token(token, altered, secret=secret)


def test_erp_mcp_registers_all_13_tools_and_enforces_bearer_auth() -> None:
    app = create_erp_mcp_app(
        mcp_settings=ErpMcpSettings(
            erp_mcp_token="unit-test-mcp-token",
            erp_mcp_approval_secret="unit-test-approval-secret-1234",
        )
    )
    tools = asyncio.run(app.state.mcp_server.list_tools())
    assert tuple(t.name for t in tools) == TOOL_NAMES
    assert len(tools) == 13

    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert (
            client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code
            == 401
        )
        assert (
            client.post(
                "/mcp",
                headers={"Authorization": "Bearer wrong-token"},
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            ).status_code
            == 401
        )


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _extract_tool_json(result: Any) -> dict[str, Any]:
    if getattr(result, "structured_content", None):
        return dict(result.structured_content)
    for item in result.content:
        text = getattr(item, "text", None)
        if text:
            parsed: dict[str, Any] = json.loads(text)
            return parsed
    raise AssertionError(f"Tool result contained no JSON payload: {result}")


def test_live_erp_mcp_client_exercises_all_13_tools() -> None:
    """Live MCP Streamable HTTP client test against seeded throwaway Postgres + Moto."""
    test_db_url = os.environ.get("CLEARLEDGER_TEST_DATABASE_URL")
    test_aws_url = os.environ.get("CLEARLEDGER_TEST_AWS_ENDPOINT_URL")
    if not test_db_url or not test_aws_url:
        pytest.skip(
            "Set CLEARLEDGER_TEST_DATABASE_URL and CLEARLEDGER_TEST_AWS_ENDPOINT_URL "
            "to run live ERP MCP client integration tests."
        )

    repo_root = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", test_db_url)
    command.upgrade(alembic_cfg, "head")

    aws_settings = AwsSettings(
        aws_region="us-east-2",
        aws_endpoint_url=test_aws_url,
        aws_access_key_id="test",
        aws_secret_access_key="test",
        clearledger_artifacts_bucket="clearledger-mcp-test-artifacts",
    )
    ensure_aws_resources(aws_settings)
    seed_database(test_db_url, seed=42, reset=True, artifact_store=ArtifactStore(aws_settings))

    mcp_token = "live-integration-mcp-token"
    approval_secret = "live-integration-approval-secret-9999"
    app = create_erp_mcp_app(
        mcp_settings=ErpMcpSettings(
            database_url=test_db_url,
            erp_mcp_token=mcp_token,
            erp_mcp_approval_secret=approval_secret,
        ),
        aws_settings=aws_settings,
    )

    port = _find_free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 10.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "ERP MCP test server failed to start."

    async def _run_mcp_client_checks() -> None:
        url = f"http://127.0.0.1:{port}/mcp"
        http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {mcp_token}"})
        async with http_client:
            async with streamable_http_client(url, http_client=http_client) as (
                read_stream,
                write_stream,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    assert tuple(t.name for t in listed.tools) == TOOL_NAMES

                    # 1. Procurement tools
                    po = _extract_tool_json(
                        await session.call_tool("get_purchase_order", {"po_number": "PO-2026-OP01"})
                    )
                    assert po["found"] is True
                    assert po["entity_code"] == "US-HQ"
                    assert po["total_amount"] == "13800.0000"
                    assert po["entity_clerk_approval_cap"] == "5000.0000"

                    grs = _extract_tool_json(
                        await session.call_tool(
                            "list_goods_receipts", {"po_number": "PO-2026-OP17"}
                        )
                    )
                    assert grs["receipt_count"] == 2
                    assert grs["cumulative_qty_by_sku"]["SKU-EU-VALVE"] == "40.0000"

                    susp = _extract_tool_json(
                        await session.call_tool(
                            "get_vendor_master", {"vendor_id_or_code": "VEND-SUSP"}
                        )
                    )
                    assert susp["status"] == "suspended"

                    bank_hist = _extract_tool_json(
                        await session.call_tool(
                            "get_vendor_bank_history",
                            {
                                "vendor_id_or_code": "VEND-BANKCHG",
                                "reference_date": "2026-10-20T08:00:00+00:00",
                            },
                        )
                    )
                    assert bank_hist["within_fraud_window"] is True
                    assert 30.0 <= bank_hist["hours_since_bank_change"] <= 40.0

                    # 2. Subledger read tools
                    inv = _extract_tool_json(
                        await session.call_tool(
                            "get_invoice", {"invoice_id_or_number": "INV-2026-OP04"}
                        )
                    )
                    assert inv["has_source_pdf"] is True
                    assert len(inv["line_items"]) == 2

                    vinvs = _extract_tool_json(
                        await session.call_tool(
                            "list_vendor_invoices",
                            {
                                "vendor_id_or_code": "VEND-CONSULT",
                                "entity_code": "US-HQ",
                                "days_window": 3,
                                "reference_date": "2026-10-18",
                            },
                        )
                    )
                    inv_nums = {row["invoice_number"] for row in vinvs["invoices"]}
                    assert {"INV-STR-501", "INV-STR-502"}.issubset(inv_nums)

                    cms = _extract_tool_json(
                        await session.call_tool(
                            "list_credit_memos",
                            {"vendor_id_or_code": "VEND-HW", "status": "open"},
                        )
                    )
                    assert any(m["memo_number"] == "CM-2026-019" for m in cms["credit_memos"])

                    closed_fp = _extract_tool_json(
                        await session.call_tool(
                            "check_fiscal_period",
                            {"entity_code": "US-HQ", "period_code_or_date": "2026-09-25"},
                        )
                    )
                    assert closed_fp["status"] == "closed"
                    assert closed_fp["is_open"] is False

                    open_fp = _extract_tool_json(
                        await session.call_tool(
                            "check_fiscal_period",
                            {"entity_code": "US-HQ", "period_code_or_date": "2026-10"},
                        )
                    )
                    assert open_fp["is_open"] is True

                    bad_gl = _extract_tool_json(
                        await session.call_tool("get_gl_account", {"account_code": "5999-LEGACY"})
                    )
                    assert bad_gl["found"] is True
                    assert bad_gl["is_active"] is False

                    fx = _extract_tool_json(
                        await session.call_tool(
                            "get_fx_rate",
                            {
                                "from_currency": "EUR",
                                "to_currency": "USD",
                                "rate_date": "2026-10-15",
                            },
                        )
                    )
                    assert fx["rate"] == "1.09500000"

                    # 3. Bank Feed tools + Moto S3 remittance email retrieval
                    btx = _extract_tool_json(
                        await session.call_tool(
                            "search_bank_transactions",
                            {"entity_code": "US-HQ", "counterparty_or_ref": "BANK-OP10"},
                        )
                    )
                    assert btx["count"] == 1
                    assert btx["transactions"][0]["amount"] == "24350.0000"

                    remit = _extract_tool_json(
                        await session.call_tool(
                            "get_remittance_advice",
                            {"bank_tx_id_or_ref": "BANK-OP10-LUMPSUM"},
                        )
                    )
                    assert "INV-2026-OP10A" in remit["remittance_text"]
                    assert "CM-2026-OP10" in remit["remittance_text"]

                    # 4. Approval-gated post_journal_entry write checks
                    valid_draft = _sample_je_draft(period_code="2026-10", gl_debit="5190")
                    valid_payload = valid_draft.model_dump(mode="json")

                    # 4a. Reject unsigned JE write
                    unsigned = await session.call_tool(
                        "post_journal_entry",
                        {"entry_payload": valid_payload, "approval_token": ""},
                    )
                    assert unsigned.is_error is True

                    # 4b. Reject closed fiscal period even with valid Controller signature
                    closed_draft = _sample_je_draft(period_code="2026-09", gl_debit="5190")
                    closed_tok = mint_je_approval_token(
                        closed_draft,
                        approved_by="priya.controller",
                        approver_role="controller",
                        secret=approval_secret,
                    )
                    closed_res = await session.call_tool(
                        "post_journal_entry",
                        {
                            "entry_payload": closed_draft.model_dump(mode="json"),
                            "approval_token": closed_tok,
                        },
                    )
                    assert closed_res.is_error is True

                    # 4c. Reject inactive GL account even with valid Controller signature
                    bad_gl_draft = _sample_je_draft(period_code="2026-10", gl_debit="5999-LEGACY")
                    bad_gl_tok = mint_je_approval_token(
                        bad_gl_draft,
                        approved_by="priya.controller",
                        approver_role="controller",
                        secret=approval_secret,
                    )
                    bad_gl_res = await session.call_tool(
                        "post_journal_entry",
                        {
                            "entry_payload": bad_gl_draft.model_dump(mode="json"),
                            "approval_token": bad_gl_tok,
                        },
                    )
                    assert bad_gl_res.is_error is True

                    # 4d. Accept valid Controller-signed balanced JE in open period
                    good_tok = mint_je_approval_token(
                        valid_draft,
                        approved_by="priya.controller",
                        approver_role="controller",
                        secret=approval_secret,
                    )
                    posted_res = await session.call_tool(
                        "post_journal_entry",
                        {"entry_payload": valid_payload, "approval_token": good_tok},
                    )
                    assert posted_res.is_error is False
                    posted = _extract_tool_json(posted_res)
                    assert posted["posted"] is True
                    assert posted["approved_by"] == "priya.controller"
                    assert posted["total_debits"] == "38.0000"

    try:
        asyncio.run(_run_mcp_client_checks())
        engine = create_engine(test_db_url)
        try:
            with Session(engine) as session:
                assert session.scalar(select(func.count(JournalEntry.je_id))) == 1
        finally:
            engine.dispose()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
