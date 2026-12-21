"""FastAPI / ASGI entrypoint for the ClearLedger ERP & Bank MCP Server."""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings

from clearledger_core.aws import ArtifactStore, AwsSettings
from clearledger_core.config import ServiceSettings
from clearledger_core.db import create_session_factory, create_sync_engine
from clearledger_core.health import create_service_app
from clearledger_erp_mcp.config import ErpMcpSettings
from clearledger_erp_mcp.server import build_mcp_server
from clearledger_erp_mcp.tools import ErpToolset


def create_erp_mcp_app(
    *,
    service_settings: ServiceSettings | None = None,
    mcp_settings: ErpMcpSettings | None = None,
    aws_settings: AwsSettings | None = None,
) -> FastAPI:
    """Build the ERP & Bank MCP Server exposing /healthz and bearer-protected /mcp."""
    cfg = mcp_settings or ErpMcpSettings()
    engine = create_sync_engine(cfg.database_url)
    session_factory = create_session_factory(engine)
    artifact_store = ArtifactStore(aws_settings or AwsSettings())

    toolset = ErpToolset(
        session_factory=session_factory,
        artifact_store=artifact_store,
        approval_secret=cfg.erp_mcp_approval_secret,
        bank_change_fraud_window_hours=cfg.bank_change_fraud_window_hours,
    )
    mcp_server = build_mcp_server(toolset)
    mcp_http_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp_server.session_manager.run():
            try:
                yield
            finally:
                engine.dispose()

    app = create_service_app(
        service_name="erp-mcp",
        title="ClearLedger ERP & Bank MCP Server",
        settings=service_settings,
    )
    app.router.lifespan_context = lifespan

    expected_token = cfg.erp_mcp_token

    @app.middleware("http")
    async def require_internal_bearer_token(
        request: Request,
        call_next: Any,
    ) -> Response:
        if request.url.path.startswith("/mcp"):
            auth_header = request.headers.get("authorization", "")
            if not auth_header.lower().startswith("bearer "):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Missing Bearer token for ERP MCP endpoint."},
                )
            presented = auth_header[7:].strip()
            if not expected_token or not hmac.compare_digest(presented, expected_token):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Invalid ERP MCP Bearer token."},
                )
        response: Response = await call_next(request)
        return response

    app.state.mcp_server = mcp_server
    app.state.toolset = toolset
    app.mount("/", mcp_http_app)
    return app


app = create_erp_mcp_app()
