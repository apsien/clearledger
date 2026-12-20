"""Health & worker control entrypoint for the ClearLedger Worker service."""

from clearledger_core.health import create_service_app

app = create_service_app(
    service_name="worker",
    title="ClearLedger Worker",
)
