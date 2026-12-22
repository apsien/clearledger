"""Configuration for the ClearLedger Tier-2 LangGraph Worker service."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    """Runtime settings for SQS consumption, ERP MCP client, Gateway, and LangGraph."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    clearledger_env: str = "local"
    database_url: str = (
        "postgresql+psycopg://clearledger:clearledger_local_dev@localhost:20543/clearledger"
    )
    worker_api_key: str = "clearledger-local-worker-key"
    worker_url: str = "http://localhost:20803"

    # Dedicated ERP MCP Server connection
    erp_mcp_url: str = "http://localhost:20801/mcp"
    erp_mcp_token: str = "clearledger-local-erp-mcp-token"
    erp_mcp_approval_secret: str = "clearledger-local-je-approval-secret-key"

    # Dedicated LLM & RAG Gateway connection
    gateway_url: str = "http://localhost:20802"
    gateway_api_key: str = "clearledger-local-gateway-key"

    # SQS consumer settings
    worker_sqs_enabled: bool = False
    worker_shadow_sqs_enabled: bool = False
    worker_poll_wait_seconds: int = 5
    worker_max_messages: int = 5
    graph_version: str = "tier2-langgraph-v1"
    challenger_graph_version: str = "tier2-langgraph-v1-challenger"

    def psycopg_conninfo(self) -> str:
        """Convert SQLAlchemy psycopg URL into a raw libpq URI for psycopg_pool."""
        if self.database_url.startswith("postgresql+psycopg://"):
            return "postgresql://" + self.database_url.removeprefix("postgresql+psycopg://")
        return self.database_url
