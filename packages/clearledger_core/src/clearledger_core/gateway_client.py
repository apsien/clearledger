"""Shared Pydantic contracts and internal HTTP client for the ClearLedger LLM Gateway."""

from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class GatewayTraceMetadata(BaseModel):
    """Observability and budget-attribution metadata propagated across gateway calls."""

    entity_code: str | None = None
    exception_id: str | None = None
    variant: Literal["champion", "challenger"] = "champion"
    langsmith_trace_id: str | None = None
    request_id: str | None = None
    step_name: str | None = None


class ChatMessage(BaseModel):
    """Single conversation turn (plain text or multimodal content blocks)."""

    role: Literal["user", "assistant"]
    content: str | list[dict[str, Any]]


class ChatRequest(BaseModel):
    """Typed chat completion request sent by internal ClearLedger services."""

    tier: Literal["fast", "reasoning"] = "fast"
    system: str | None = None
    messages: list[ChatMessage] = Field(min_length=1)
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    metadata: GatewayTraceMetadata = Field(default_factory=GatewayTraceMetadata)
    provider_override: Literal["anthropic", "bedrock", "stub"] | None = None


class TokenUsage(BaseModel):
    """Token consumption and Decimal-formatted USD cost estimate."""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: str = "0.000000"


class ChatResponse(BaseModel):
    """Typed chat completion response returned by the ClearLedger LLM Gateway."""

    text: str
    provider: str
    model: str
    tier: Literal["fast", "reasoning"]
    failover_used: bool = False
    latency_ms: int
    usage: TokenUsage
    metadata: GatewayTraceMetadata


class EmbedRequest(BaseModel):
    """Batch text embedding request (always 1024-dim output for pgvector parity)."""

    texts: list[str] = Field(min_length=1, max_length=128)
    input_type: Literal["document", "query"] = "document"
    metadata: GatewayTraceMetadata = Field(default_factory=GatewayTraceMetadata)
    provider_override: Literal["voyage", "bedrock_titan", "stub"] | None = None


class EmbedResponse(BaseModel):
    """Batch 1024-dim text embedding response."""

    embeddings: list[list[float]]
    dimensions: int
    provider: str
    model: str
    latency_ms: int
    usage: TokenUsage
    metadata: GatewayTraceMetadata


class RerankRequest(BaseModel):
    """Cross-encoder rerank request over candidate policy/contract clauses."""

    query: str = Field(min_length=1)
    documents: list[str] = Field(min_length=1, max_length=100)
    top_k: int = Field(default=5, ge=1, le=50)
    metadata: GatewayTraceMetadata = Field(default_factory=GatewayTraceMetadata)
    provider_override: Literal["voyage", "noop"] | None = None


class RerankResultItem(BaseModel):
    """Single reranked candidate document with relevance score."""

    index: int
    relevance_score: float
    document: str


class RerankResponse(BaseModel):
    """Ordered top-k reranked documents."""

    results: list[RerankResultItem]
    provider: str
    model: str
    latency_ms: int
    usage: TokenUsage
    metadata: GatewayTraceMetadata


class GatewayStatusResponse(BaseModel):
    """Operational status snapshot of gateway providers, circuit breaker, and daily budget."""

    environment: str
    chat_primary_provider: str
    chat_failover_provider: str
    embedding_provider: str
    rerank_provider: str
    anthropic_circuit_state: str
    anthropic_consecutive_failures: int
    daily_spend_usd: str
    daily_budget_usd: str
    shadow_shed_threshold_usd: str
    rpm_limit: int
    tpm_limit: int
    redis_connected: bool


class GatewayClientSettings(BaseSettings):
    """Connection settings for internal services calling ClearLedger Gateway."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gateway_url: str = "http://localhost:20802"
    gateway_api_key: str = "clearledger-local-gateway-key"
    gateway_timeout_seconds: float = 60.0


class GatewayClient:
    """Async internal HTTP client for ClearLedger services (no provider keys required)."""

    def __init__(
        self,
        settings: GatewayClientSettings | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings or GatewayClientSettings()
        self._external_client = http_client

    def _headers(self, metadata: GatewayTraceMetadata | None = None) -> dict[str, str]:
        req_id = (metadata.request_id if metadata else None) or str(uuid4())
        headers = {
            "X-Gateway-Key": self._settings.gateway_api_key,
            "X-Request-Id": req_id,
        }
        if metadata and metadata.langsmith_trace_id:
            headers["X-LangSmith-Trace-Id"] = metadata.langsmith_trace_id
        return headers

    async def _post(
        self,
        path: str,
        payload: BaseModel,
        metadata: GatewayTraceMetadata | None = None,
    ) -> dict[str, Any]:
        url = f"{self._settings.gateway_url.rstrip('/')}{path}"
        headers = self._headers(metadata)
        if self._external_client is not None:
            resp = await self._external_client.post(
                url,
                json=payload.model_dump(mode="json"),
                headers=headers,
            )
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
            return data

        async with httpx.AsyncClient(timeout=self._settings.gateway_timeout_seconds) as client:
            resp = await client.post(
                url,
                json=payload.model_dump(mode="json"),
                headers=headers,
            )
            resp.raise_for_status()
            out: dict[str, Any] = resp.json()
            return out

    async def chat(self, request: ChatRequest) -> ChatResponse:
        raw = await self._post("/v1/chat", request, request.metadata)
        return ChatResponse.model_validate(raw)

    async def embed(self, request: EmbedRequest) -> EmbedResponse:
        raw = await self._post("/v1/embed", request, request.metadata)
        return EmbedResponse.model_validate(raw)

    async def rerank(self, request: RerankRequest) -> RerankResponse:
        raw = await self._post("/v1/rerank", request, request.metadata)
        return RerankResponse.model_validate(raw)

    async def status(self) -> GatewayStatusResponse:
        url = f"{self._settings.gateway_url.rstrip('/')}/v1/status"
        headers = self._headers()
        if self._external_client is not None:
            resp = await self._external_client.get(url, headers=headers)
            resp.raise_for_status()
            return GatewayStatusResponse.model_validate(resp.json())

        async with httpx.AsyncClient(timeout=self._settings.gateway_timeout_seconds) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            return GatewayStatusResponse.model_validate(resp.json())
