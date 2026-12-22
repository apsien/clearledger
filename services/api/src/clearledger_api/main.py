"""FastAPI entrypoint and application factory for the ClearLedger API service."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic_settings import BaseSettings, SettingsConfigDict

from clearledger_api.routes.auth import auth_router, demo_auth_router
from clearledger_api.routes.policies import policies_router
from clearledger_api.routes.reconciliation import reconciliation_router
from clearledger_api.routes.shadow import shadow_router
from clearledger_core.auth import AuthSettings, DemoIdP, JwtVerifier
from clearledger_core.aws import ArtifactStore, AwsSettings
from clearledger_core.config import ServiceSettings
from clearledger_core.gateway_client import GatewayClient
from clearledger_core.health import create_service_app
from clearledger_core.sqs import SqsPublisher


class ApiRuntimeSettings(BaseSettings):
    """Runtime rollout and shadow-mode toggles for the ClearLedger API."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    rollout_mode: Literal["shadow", "hitl_copilot", "auto_post"] = "hitl_copilot"
    shadow_mode_enabled: bool = False
    rag_use_gateway: bool = False
    worker_url: str = "http://localhost:20803"
    worker_api_key: str = "clearledger-local-worker-key"
    cors_origins: str = "http://localhost:20300,http://127.0.0.1:20300"

    def parsed_cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


def create_api_app(
    *,
    service_settings: ServiceSettings | None = None,
    auth_settings: AuthSettings | None = None,
    runtime_settings: ApiRuntimeSettings | None = None,
    jwks_provider: Callable[[], dict[str, Any]] | None = None,
    database_url: str | None = None,
    aws_settings: AwsSettings | None = None,
    artifact_store: ArtifactStore | None = None,
    sqs_publisher: SqsPublisher | None = None,
    gateway_client: GatewayClient | None = None,
    worker_http_client: httpx.AsyncClient | None = None,
    enable_sqs: bool = True,
) -> FastAPI:
    """Build the ClearLedger API app with OIDC/JWT auth, Tier-1 routes, and optional Demo IdP."""
    auth_cfg = auth_settings or AuthSettings()
    auth_cfg.validate_runtime_safety()
    runtime_cfg = runtime_settings or ApiRuntimeSettings()

    @asynccontextmanager
    async def _lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine = getattr(fastapi_app.state, "db_engine", None)
            if engine is not None:
                engine.dispose()

    app = create_service_app(
        service_name="api",
        title="ClearLedger API",
        settings=service_settings,
        lifespan=_lifespan,
    )

    origins = runtime_cfg.parsed_cors_origins()
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-Id"],
        )

    demo_idp: DemoIdP | None = None
    effective_jwks_provider = jwks_provider
    if auth_cfg.auth_mode == "demo_idp":
        demo_idp = DemoIdP(auth_cfg)
        if effective_jwks_provider is None:
            effective_jwks_provider = demo_idp.jwks_document
        app.include_router(demo_auth_router)

    app.state.auth_settings = auth_cfg
    app.state.demo_idp = demo_idp
    app.state.jwt_verifier = JwtVerifier(auth_cfg, jwks_provider=effective_jwks_provider)
    app.state.database_url = database_url
    app.state.db_engine = None
    app.state.session_factory = None
    app.state.default_rollout_mode = runtime_cfg.rollout_mode
    app.state.shadow_mode_enabled = runtime_cfg.shadow_mode_enabled
    app.state.artifact_store = (
        artifact_store if artifact_store is not None else ArtifactStore(aws_settings)
    )
    app.state.sqs_publisher = (
        sqs_publisher
        if sqs_publisher is not None
        else (SqsPublisher(aws_settings) if enable_sqs else None)
    )
    app.state.gateway_client = (
        gateway_client
        if gateway_client is not None
        else (GatewayClient() if runtime_cfg.rag_use_gateway else None)
    )
    app.state.worker_url = runtime_cfg.worker_url
    app.state.worker_api_key = runtime_cfg.worker_api_key
    app.state.worker_http_client = worker_http_client

    app.include_router(auth_router)
    app.include_router(reconciliation_router)
    app.include_router(policies_router)
    app.include_router(shadow_router)
    return app


app = create_api_app()
