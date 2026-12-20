"""FastAPI entrypoint for the ClearLedger LLM & RAG Gateway."""

from clearledger_core.health import create_service_app

app = create_service_app(
    service_name="gateway",
    title="ClearLedger LLM & RAG Gateway",
)
