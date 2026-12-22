"""FastAPI entrypoint and application factory for the ClearLedger LLM & RAG Gateway."""

from __future__ import annotations

import hmac
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import uuid4

import redis.asyncio as aioredis
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status

from clearledger_core.config import ServiceSettings
from clearledger_core.gateway_client import (
    ChatRequest,
    ChatResponse,
    EmbedRequest,
    EmbedResponse,
    GatewayStatusResponse,
    RerankRequest,
    RerankResponse,
)
from clearledger_core.health import create_service_app
from clearledger_core.telemetry import get_metrics
from clearledger_gateway.config import GatewaySettings
from clearledger_gateway.controls import (
    ControlBackend,
    GatewayControlError,
    GatewayControls,
    RedisControlBackend,
)
from clearledger_gateway.providers import (
    ChatProvider,
    EmbeddingProvider,
    GatewayRouter,
    ProviderError,
    RerankProvider,
)


def _require_gateway_key(
    request: Request,
    x_gateway_key: Annotated[str | None, Header(alias="X-Gateway-Key")] = None,
) -> None:
    expected: str = request.app.state.gateway_settings.gateway_api_key
    if not x_gateway_key or not hmac.compare_digest(x_gateway_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Gateway-Key header.",
        )


def _get_controls(request: Request) -> GatewayControls:
    controls: GatewayControls | None = request.app.state.controls
    if controls is None:
        cfg: GatewaySettings = request.app.state.gateway_settings
        redis_client = aioredis.from_url(cfg.redis_url, decode_responses=True)
        backend: ControlBackend = RedisControlBackend(redis_client)
        controls = GatewayControls(cfg, backend)
        request.app.state.controls = controls
    return controls


def _get_router(request: Request) -> GatewayRouter:
    router: GatewayRouter | None = request.app.state.router
    if router is None:
        cfg: GatewaySettings = request.app.state.gateway_settings
        controls = _get_controls(request)
        router = GatewayRouter(
            cfg,
            controls,
            anthropic_provider=request.app.state.anthropic_provider,
            bedrock_provider=request.app.state.bedrock_provider,
            stub_chat_provider=request.app.state.stub_chat_provider,
            voyage_embed_provider=request.app.state.voyage_embed_provider,
            bedrock_embed_provider=request.app.state.bedrock_embed_provider,
            stub_embed_provider=request.app.state.stub_embed_provider,
            voyage_rerank_provider=request.app.state.voyage_rerank_provider,
            noop_rerank_provider=request.app.state.noop_rerank_provider,
        )
        request.app.state.router = router
    return router


def create_gateway_app(
    *,
    service_settings: ServiceSettings | None = None,
    gateway_settings: GatewaySettings | None = None,
    control_backend: ControlBackend | None = None,
    anthropic_provider: ChatProvider | None = None,
    bedrock_provider: ChatProvider | None = None,
    stub_chat_provider: ChatProvider | None = None,
    voyage_embed_provider: EmbeddingProvider | None = None,
    bedrock_embed_provider: EmbeddingProvider | None = None,
    stub_embed_provider: EmbeddingProvider | None = None,
    voyage_rerank_provider: RerankProvider | None = None,
    noop_rerank_provider: RerankProvider | None = None,
) -> FastAPI:
    """Build the ClearLedger LLM & RAG Gateway app with Redis controls and provider failover."""
    cfg = gateway_settings or GatewaySettings()

    @asynccontextmanager
    async def _lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            ctrl: GatewayControls | None = getattr(fastapi_app.state, "controls", None)
            if ctrl is not None:
                await ctrl.aclose()

    app = create_service_app(
        service_name="gateway",
        title="ClearLedger LLM & RAG Gateway",
        settings=service_settings,
        lifespan=_lifespan,
    )

    app.state.gateway_settings = cfg
    app.state.controls = GatewayControls(cfg, control_backend) if control_backend else None
    app.state.router = None
    app.state.anthropic_provider = anthropic_provider
    app.state.bedrock_provider = bedrock_provider
    app.state.stub_chat_provider = stub_chat_provider
    app.state.voyage_embed_provider = voyage_embed_provider
    app.state.bedrock_embed_provider = bedrock_embed_provider
    app.state.stub_embed_provider = stub_embed_provider
    app.state.voyage_rerank_provider = voyage_rerank_provider
    app.state.noop_rerank_provider = noop_rerank_provider

    @app.post(
        "/v1/chat",
        response_model=ChatResponse,
        tags=["gateway"],
        dependencies=[Depends(_require_gateway_key)],
    )
    async def chat_endpoint(
        body: ChatRequest,
        request: Request,
        response: Response,
        x_request_id: Annotated[str | None, Header(alias="X-Request-Id")] = None,
        x_langsmith_trace_id: Annotated[str | None, Header(alias="X-LangSmith-Trace-Id")] = None,
    ) -> ChatResponse:
        if not body.metadata.request_id:
            body.metadata.request_id = x_request_id or str(uuid4())
        if not body.metadata.langsmith_trace_id and x_langsmith_trace_id:
            body.metadata.langsmith_trace_id = x_langsmith_trace_id

        router = _get_router(request)
        t0 = time.perf_counter()
        try:
            result = await router.chat(body)
        except GatewayControlError as exc:
            get_metrics().record_gateway_call(
                endpoint="chat",
                provider=request.app.state.gateway_settings.gateway_chat_provider,
                model=body.tier,
                tier=body.tier,
                variant=body.metadata.variant,
                failover_used=False,
                status="rate_limited",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                cost_usd=0.0,
            )
            headers = {"Retry-After": str(exc.retry_after_seconds)}
            if exc.shed:
                headers["X-Budget-Shed"] = "challenger"
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(exc),
                headers=headers,
            ) from exc
        except ProviderError as exc:
            get_metrics().record_gateway_call(
                endpoint="chat",
                provider=request.app.state.gateway_settings.gateway_chat_provider,
                model=body.tier,
                tier=body.tier,
                variant=body.metadata.variant,
                failover_used=False,
                status="error",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                cost_usd=0.0,
            )
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        get_metrics().record_gateway_call(
            endpoint="chat",
            provider=result.provider,
            model=result.model,
            tier=body.tier,
            variant=body.metadata.variant,
            failover_used=result.failover_used,
            status="ok",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            cost_usd=float(result.usage.estimated_cost_usd),
        )
        response.headers["X-Request-Id"] = result.metadata.request_id or ""
        response.headers["X-Gateway-Provider"] = result.provider
        response.headers["X-Gateway-Model"] = result.model
        response.headers["X-Gateway-Failover"] = "true" if result.failover_used else "false"
        response.headers["X-Gateway-Cost-USD"] = result.usage.estimated_cost_usd
        return result

    @app.post(
        "/v1/embed",
        response_model=EmbedResponse,
        tags=["gateway"],
        dependencies=[Depends(_require_gateway_key)],
    )
    async def embed_endpoint(
        body: EmbedRequest,
        request: Request,
        response: Response,
        x_request_id: Annotated[str | None, Header(alias="X-Request-Id")] = None,
        x_langsmith_trace_id: Annotated[str | None, Header(alias="X-LangSmith-Trace-Id")] = None,
    ) -> EmbedResponse:
        if not body.metadata.request_id:
            body.metadata.request_id = x_request_id or str(uuid4())
        if not body.metadata.langsmith_trace_id and x_langsmith_trace_id:
            body.metadata.langsmith_trace_id = x_langsmith_trace_id

        router = _get_router(request)
        t0 = time.perf_counter()
        try:
            result = await router.embed(body)
        except GatewayControlError as exc:
            get_metrics().record_gateway_call(
                endpoint="embed",
                provider=request.app.state.gateway_settings.gateway_embed_provider,
                model="embed",
                tier="embed",
                variant=body.metadata.variant,
                failover_used=False,
                status="rate_limited",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                cost_usd=0.0,
            )
            headers = {"Retry-After": str(exc.retry_after_seconds)}
            if exc.shed:
                headers["X-Budget-Shed"] = "challenger"
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(exc),
                headers=headers,
            ) from exc
        except ProviderError as exc:
            get_metrics().record_gateway_call(
                endpoint="embed",
                provider=request.app.state.gateway_settings.gateway_embed_provider,
                model="embed",
                tier="embed",
                variant=body.metadata.variant,
                failover_used=False,
                status="error",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                cost_usd=0.0,
            )
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        get_metrics().record_gateway_call(
            endpoint="embed",
            provider=result.provider,
            model=result.model,
            tier="embed",
            variant=body.metadata.variant,
            failover_used=False,
            status="ok",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            cost_usd=float(result.usage.estimated_cost_usd),
        )
        response.headers["X-Request-Id"] = result.metadata.request_id or ""
        response.headers["X-Gateway-Provider"] = result.provider
        response.headers["X-Gateway-Model"] = result.model
        response.headers["X-Gateway-Cost-USD"] = result.usage.estimated_cost_usd
        return result

    @app.post(
        "/v1/rerank",
        response_model=RerankResponse,
        tags=["gateway"],
        dependencies=[Depends(_require_gateway_key)],
    )
    async def rerank_endpoint(
        body: RerankRequest,
        request: Request,
        response: Response,
        x_request_id: Annotated[str | None, Header(alias="X-Request-Id")] = None,
        x_langsmith_trace_id: Annotated[str | None, Header(alias="X-LangSmith-Trace-Id")] = None,
    ) -> RerankResponse:
        if not body.metadata.request_id:
            body.metadata.request_id = x_request_id or str(uuid4())
        if not body.metadata.langsmith_trace_id and x_langsmith_trace_id:
            body.metadata.langsmith_trace_id = x_langsmith_trace_id

        router = _get_router(request)
        t0 = time.perf_counter()
        try:
            result = await router.rerank(body)
        except GatewayControlError as exc:
            get_metrics().record_gateway_call(
                endpoint="rerank",
                provider=request.app.state.gateway_settings.gateway_rerank_provider,
                model="rerank",
                tier="rerank",
                variant=body.metadata.variant,
                failover_used=False,
                status="rate_limited",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                cost_usd=0.0,
            )
            headers = {"Retry-After": str(exc.retry_after_seconds)}
            if exc.shed:
                headers["X-Budget-Shed"] = "challenger"
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(exc),
                headers=headers,
            ) from exc
        except ProviderError as exc:
            get_metrics().record_gateway_call(
                endpoint="rerank",
                provider=request.app.state.gateway_settings.gateway_rerank_provider,
                model="rerank",
                tier="rerank",
                variant=body.metadata.variant,
                failover_used=False,
                status="error",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                cost_usd=0.0,
            )
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        get_metrics().record_gateway_call(
            endpoint="rerank",
            provider=result.provider,
            model=result.model,
            tier="rerank",
            variant=body.metadata.variant,
            failover_used=False,
            status="ok",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            cost_usd=float(result.usage.estimated_cost_usd),
        )
        response.headers["X-Request-Id"] = result.metadata.request_id or ""
        response.headers["X-Gateway-Provider"] = result.provider
        response.headers["X-Gateway-Model"] = result.model
        response.headers["X-Gateway-Cost-USD"] = result.usage.estimated_cost_usd
        return result

    @app.get(
        "/v1/status",
        response_model=GatewayStatusResponse,
        tags=["gateway"],
        dependencies=[Depends(_require_gateway_key)],
    )
    async def status_endpoint(request: Request) -> GatewayStatusResponse:
        controls = _get_controls(request)
        snap = await controls.snapshot()
        gw_cfg: GatewaySettings = request.app.state.gateway_settings
        return GatewayStatusResponse(
            environment=gw_cfg.clearledger_env,
            chat_primary_provider=gw_cfg.gateway_chat_provider,
            chat_failover_provider=gw_cfg.gateway_chat_failover_provider,
            embedding_provider=gw_cfg.gateway_embed_provider,
            rerank_provider=gw_cfg.gateway_rerank_provider,
            anthropic_circuit_state=snap.anthropic_circuit_state,
            anthropic_consecutive_failures=snap.anthropic_consecutive_failures,
            daily_spend_usd=f"{snap.daily_spend_usd:.6f}",
            daily_budget_usd=f"{gw_cfg.daily_budget_usd:.6f}",
            shadow_shed_threshold_usd=f"{gw_cfg.shadow_shed_threshold_usd:.6f}",
            rpm_limit=gw_cfg.rpm_limit,
            tpm_limit=gw_cfg.tpm_limit,
            redis_connected=snap.redis_connected,
        )

    return app


app = create_gateway_app()
