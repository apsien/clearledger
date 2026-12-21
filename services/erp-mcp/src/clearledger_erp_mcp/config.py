"""Configuration settings for the ClearLedger ERP & Bank MCP Server."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class ErpMcpSettings(BaseSettings):
    """Runtime settings for services/erp-mcp."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = (
        "postgresql+psycopg://clearledger:clearledger_local_dev@localhost:20543/clearledger"
    )
    erp_mcp_token: str = "clearledger-local-erp-mcp-token"
    erp_mcp_approval_secret: str = "clearledger-local-je-approval-secret-key"
    bank_change_fraud_window_hours: int = 168
