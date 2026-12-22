"""Standardized health-check app factory for ClearLedger services."""

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

from clearledger_core import __version__
from clearledger_core.config import ServiceSettings
from clearledger_core.telemetry import configure_telemetry


class HealthResponse(BaseModel):
    """Payload returned by every ClearLedger service's /healthz endpoint."""

    status: str
    service: str
    version: str
    git_sha: str
    environment: str
    timestamp: str


def create_service_app(
    service_name: str,
    title: str,
    settings: ServiceSettings | None = None,
    lifespan: Any = None,
) -> FastAPI:
    """Build a FastAPI application with a consistent /healthz endpoint."""
    cfg = settings or ServiceSettings()
    app = FastAPI(title=title, version=__version__, lifespan=lifespan)
    configure_telemetry(service_name, app=app)

    @app.get("/healthz", response_model=HealthResponse, tags=["health"])
    def healthz() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service=service_name,
            version=__version__,
            git_sha=cfg.git_sha,
            environment=cfg.env,
            timestamp=datetime.now(UTC).isoformat(),
        )

    return app
