"""Smoke tests for all ClearLedger backend service /healthz endpoints."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from clearledger_api.main import app as api_app
from clearledger_erp_mcp.main import app as erp_mcp_app
from clearledger_gateway.main import app as gateway_app
from clearledger_worker.main import app as worker_app


@pytest.mark.parametrize(
    ("service_name", "app"),
    [
        ("api", api_app),
        ("erp-mcp", erp_mcp_app),
        ("gateway", gateway_app),
        ("worker", worker_app),
    ],
)
def test_service_healthz(service_name: str, app: FastAPI) -> None:
    client = TestClient(app)
    response = client.get("/healthz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == service_name
    assert payload["version"] == "0.1.0"
    assert "timestamp" in payload
