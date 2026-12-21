"""SQLAlchemy engine and session helpers for sync migrations and async services."""

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import Session, sessionmaker


class DatabaseSettings(BaseSettings):
    """Database connection settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = (
        "postgresql+psycopg://clearledger:clearledger_local_dev@localhost:20543/clearledger"
    )
    sql_echo: bool = False


def create_sync_engine(database_url: str | None = None, *, echo: bool = False) -> Engine:
    """Create a synchronous SQLAlchemy engine (used by Alembic and CLI tools)."""
    url = database_url or DatabaseSettings().database_url
    return create_engine(url, echo=echo, pool_pre_ping=True)


def create_async_engine_from_url(
    database_url: str | None = None,
    *,
    echo: bool = False,
) -> AsyncEngine:
    """Create an async SQLAlchemy engine using psycopg's native async driver."""
    url = database_url or DatabaseSettings().database_url
    return create_async_engine(url, echo=echo, pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a bound synchronous session factory."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
