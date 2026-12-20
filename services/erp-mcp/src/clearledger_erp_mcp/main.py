"""FastAPI entrypoint for the ClearLedger ERP & Bank MCP Server."""

from clearledger_core.health import create_service_app

app = create_service_app(
    service_name="erp-mcp",
    title="ClearLedger ERP & Bank MCP Server",
)
