"""FastAPI entrypoint for the ClearLedger API service."""

from clearledger_core.health import create_service_app

app = create_service_app(
    service_name="api",
    title="ClearLedger API",
)
