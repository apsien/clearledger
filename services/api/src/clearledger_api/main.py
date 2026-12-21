"""FastAPI entrypoint and application factory for the ClearLedger API service."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI

from clearledger_api.routes.auth import auth_router, demo_auth_router
from clearledger_core.auth import AuthSettings, DemoIdP, JwtVerifier
from clearledger_core.config import ServiceSettings
from clearledger_core.health import create_service_app


def create_api_app(
    *,
    service_settings: ServiceSettings | None = None,
    auth_settings: AuthSettings | None = None,
    jwks_provider: Callable[[], dict[str, Any]] | None = None,
) -> FastAPI:
    """Build the ClearLedger API app with OIDC/JWT validation and optional non-prod Demo IdP."""
    auth_cfg = auth_settings or AuthSettings()
    auth_cfg.validate_runtime_safety()

    app = create_service_app(
        service_name="api",
        title="ClearLedger API",
        settings=service_settings,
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

    app.include_router(auth_router)
    return app


app = create_api_app()
