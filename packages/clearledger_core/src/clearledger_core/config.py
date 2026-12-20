"""Shared runtime settings for ClearLedger Python services."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class ServiceSettings(BaseSettings):
    """Base configuration common to all ClearLedger backend services."""

    model_config = SettingsConfigDict(
        env_prefix="CLEARLEDGER_",
        extra="ignore",
    )

    env: str = "local"
    git_sha: str = "dev"
    log_level: str = "INFO"
