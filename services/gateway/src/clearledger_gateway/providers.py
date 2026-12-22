"""Provider adapters (Anthropic, AWS Bedrock, Voyage AI, $0 stubs) and failover router."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import random
import re
import time
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import anthropic
import boto3
import httpx
from botocore.exceptions import ClientError

from clearledger_core.gateway_client import (
    ChatRequest,
    ChatResponse,
    EmbedRequest,
    EmbedResponse,
    RerankRequest,
    RerankResponse,
    RerankResultItem,
    TokenUsage,
)
from clearledger_gateway.config import (
    GatewaySettings,
    estimate_chat_cost_usd,
    estimate_embed_cost_usd,
    estimate_rerank_cost_usd,
)
from clearledger_gateway.controls import GatewayControls

logger = logging.getLogger("clearledger.gateway")

EMBEDDING_DIMENSIONS = 1024
_RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504, 529})


class ProviderError(Exception):
    """Non-retryable provider failure."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class RetryableProviderError(ProviderError):
    """Transient provider error (429/529/5xx/network) eligible for backoff and failover."""


@dataclass(frozen=True)
class RawChatResult:
    """Normalized response returned by any chat provider adapter."""

    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class RawEmbedResult:
    """Normalized response returned by any 1024-dim embedding provider adapter."""

    embeddings: list[list[float]]
    provider: str
    model: str
    total_tokens: int


@dataclass(frozen=True)
class RawRerankResult:
    """Normalized response returned by any rerank provider adapter."""

    results: list[RerankResultItem]
    provider: str
    model: str
    total_tokens: int


class ChatProvider(Protocol):
    """Adapter interface for chat completion backends."""

    async def complete(self, request: ChatRequest, *, model: str) -> RawChatResult: ...


class EmbeddingProvider(Protocol):
    """Adapter interface for 1024-dim text embedding backends."""

    async def embed(self, request: EmbedRequest) -> RawEmbedResult: ...


class RerankProvider(Protocol):
    """Adapter interface for cross-encoder rerank backends."""

    async def rerank(self, request: RerankRequest) -> RawRerankResult: ...


def _estimate_prompt_tokens(request: ChatRequest) -> int:
    chars = len(request.system or "")
    for msg in request.messages:
        if isinstance(msg.content, str):
            chars += len(msg.content)
        else:
            chars += len(json.dumps(msg.content, default=str))
    return max(1, chars // 4) + min(request.max_tokens, 512)


class AnthropicChatProvider:
    """Direct Anthropic Messages API adapter (retries managed externally by GatewayRouter)."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._settings = settings
        self._client: anthropic.AsyncAnthropic | None = None

    def _get_client(self) -> anthropic.AsyncAnthropic:
        if not self._settings.anthropic_api_key:
            raise ProviderError("ANTHROPIC_API_KEY is not configured on gateway.", status_code=503)
        if self._client is None:
            self._client = anthropic.AsyncAnthropic(
                api_key=self._settings.anthropic_api_key,
                max_retries=0,
            )
        return self._client

    async def complete(self, request: ChatRequest, *, model: str) -> RawChatResult:
        client = self._get_client()
        formatted_messages: list[Any] = [
            {"role": m.role, "content": m.content} for m in request.messages
        ]
        try:
            if request.system:
                msg = await client.messages.create(
                    model=model,
                    max_tokens=request.max_tokens,
                    system=request.system,
                    messages=formatted_messages,
                )
            else:
                msg = await client.messages.create(
                    model=model,
                    max_tokens=request.max_tokens,
                    messages=formatted_messages,
                )
        except (
            anthropic.RateLimitError,
            anthropic.OverloadedError,
            anthropic.APIConnectionError,
            anthropic.APITimeoutError,
            anthropic.InternalServerError,
            anthropic.ServiceUnavailableError,
            anthropic.GatewayTimeoutError,
        ) as exc:
            status_code = getattr(exc, "status_code", 503) or 503
            raise RetryableProviderError(
                f"Anthropic transient error ({status_code}): {exc}",
                status_code=int(status_code),
            ) from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code in _RETRYABLE_STATUS_CODES:
                raise RetryableProviderError(
                    f"Anthropic HTTP {exc.status_code}: {exc}",
                    status_code=exc.status_code,
                ) from exc
            raise ProviderError(
                f"Anthropic HTTP {exc.status_code}: {exc}",
                status_code=exc.status_code,
            ) from exc

        text_parts: list[str] = []
        for block in msg.content:
            block_text = getattr(block, "text", None)
            if isinstance(block_text, str):
                text_parts.append(block_text)

        return RawChatResult(
            text="\n".join(text_parts),
            provider="anthropic",
            model=msg.model,
            input_tokens=int(msg.usage.input_tokens),
            output_tokens=int(msg.usage.output_tokens),
        )


class BedrockChatProvider:
    """AWS Bedrock Converse API adapter (failover target using IAM role credentials)."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._settings = settings
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = boto3.client("bedrock-runtime", region_name=self._settings.aws_region)
        return self._client

    @staticmethod
    def _to_bedrock_messages(request: ChatRequest) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for m in request.messages:
            if isinstance(m.content, str):
                blocks: list[dict[str, Any]] = [{"text": m.content}]
            else:
                blocks = []
                for part in m.content:
                    if part.get("type") == "text":
                        blocks.append({"text": str(part.get("text", ""))})
                    else:
                        blocks.append({"text": json.dumps(part, default=str)})
            converted.append({"role": m.role, "content": blocks})
        return converted

    def _invoke_sync(self, request: ChatRequest, *, model: str) -> RawChatResult:
        client = self._get_client()
        kwargs: dict[str, Any] = {
            "modelId": model,
            "messages": self._to_bedrock_messages(request),
            "inferenceConfig": {"maxTokens": request.max_tokens},
        }
        if request.system:
            kwargs["system"] = [{"text": request.system}]
        try:
            resp: dict[str, Any] = client.converse(**kwargs)
        except ClientError as exc:
            err = exc.response.get("Error", {})
            code = str(err.get("Code", ""))
            http_status = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 502))
            if http_status in _RETRYABLE_STATUS_CODES or code in {
                "ThrottlingException",
                "ServiceUnavailableException",
                "ModelTimeoutException",
                "InternalServerException",
            }:
                raise RetryableProviderError(
                    f"Bedrock transient error ({code}): {exc}",
                    status_code=http_status,
                ) from exc
            raise ProviderError(
                f"Bedrock error ({code}): {exc}",
                status_code=http_status,
            ) from exc

        content_blocks = resp.get("output", {}).get("message", {}).get("content", [])
        text = "\n".join(str(b["text"]) for b in content_blocks if "text" in b)
        usage = resp.get("usage", {})
        return RawChatResult(
            text=text,
            provider="bedrock",
            model=model,
            input_tokens=int(usage.get("inputTokens", 0)),
            output_tokens=int(usage.get("outputTokens", 0)),
        )

    async def complete(self, request: ChatRequest, *, model: str) -> RawChatResult:
        return await asyncio.to_thread(self._invoke_sync, request, model=model)


class StubChatProvider:
    """Deterministic $0 chat provider for offline CI and local zero-cost runs."""

    async def complete(self, request: ChatRequest, *, model: str) -> RawChatResult:
        last_content = request.messages[-1].content
        preview = (
            last_content[:120]
            if isinstance(last_content, str)
            else json.dumps(last_content, default=str)[:120]
        )
        text = f"[stub:{request.tier}] Deterministic gateway response for: {preview}"
        in_tok = _estimate_prompt_tokens(request)
        out_tok = max(8, len(text) // 4)
        return RawChatResult(
            text=text,
            provider="stub",
            model=f"stub-{request.tier}",
            input_tokens=in_tok,
            output_tokens=out_tok,
        )


class VoyageEmbeddingProvider:
    """Voyage AI REST /v1/embeddings adapter (1024-dim finance-domain embeddings)."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._settings = settings

    async def embed(self, request: EmbedRequest) -> RawEmbedResult:
        if not self._settings.voyage_api_key:
            raise ProviderError("VOYAGE_API_KEY is not configured on gateway.", status_code=503)
        url = f"{self._settings.voyage_base_url.rstrip('/')}/embeddings"
        body: dict[str, Any] = {
            "input": request.texts,
            "model": self._settings.voyage_embed_model,
            "input_type": request.input_type,
        }
        headers = {
            "Authorization": f"Bearer {self._settings.voyage_api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise RetryableProviderError(
                f"Voyage embed transport error: {exc}",
                status_code=503,
            ) from exc

        if resp.status_code in _RETRYABLE_STATUS_CODES:
            raise RetryableProviderError(
                f"Voyage embed HTTP {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            raise ProviderError(
                f"Voyage embed HTTP {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )

        data = resp.json()
        ordered = sorted(data["data"], key=lambda item: int(item["index"]))
        vectors = [[float(v) for v in item["embedding"]] for item in ordered]
        total_tokens = int(data.get("usage", {}).get("total_tokens", 0))
        return RawEmbedResult(
            embeddings=vectors,
            provider="voyage",
            model=str(data.get("model", self._settings.voyage_embed_model)),
            total_tokens=total_tokens,
        )


class BedrockTitanEmbeddingProvider:
    """AWS Bedrock Titan Text Embeddings V2 adapter (1024-dim normalized vectors)."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._settings = settings
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = boto3.client("bedrock-runtime", region_name=self._settings.aws_region)
        return self._client

    def _embed_sync(self, request: EmbedRequest) -> RawEmbedResult:
        client = self._get_client()
        vectors: list[list[float]] = []
        total_tokens = 0
        for text in request.texts:
            payload = json.dumps(
                {
                    "inputText": text,
                    "dimensions": EMBEDDING_DIMENSIONS,
                    "normalize": True,
                }
            )
            try:
                resp = client.invoke_model(
                    modelId=self._settings.bedrock_embed_model,
                    body=payload,
                    contentType="application/json",
                    accept="application/json",
                )
            except ClientError as exc:
                http_status = int(
                    exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 502)
                )
                if http_status in _RETRYABLE_STATUS_CODES:
                    raise RetryableProviderError(
                        f"Bedrock Titan transient error: {exc}",
                        status_code=http_status,
                    ) from exc
                raise ProviderError(
                    f"Bedrock Titan error: {exc}",
                    status_code=http_status,
                ) from exc
            parsed = json.loads(resp["body"].read().decode("utf-8"))
            vectors.append([float(v) for v in parsed["embedding"]])
            total_tokens += int(parsed.get("inputTextTokenCount", max(1, len(text) // 4)))
        return RawEmbedResult(
            embeddings=vectors,
            provider="bedrock_titan",
            model=self._settings.bedrock_embed_model,
            total_tokens=total_tokens,
        )

    async def embed(self, request: EmbedRequest) -> RawEmbedResult:
        return await asyncio.to_thread(self._embed_sync, request)


class DeterministicStubEmbeddingProvider:
    """$0 deterministic 1024-dim unit-norm vector generator for offline tests and CI."""

    @staticmethod
    def _embed_text(text: str) -> list[float]:
        # Feature-hashed bag-of-tokens into 1024 dims so lexically related texts align cleanly
        vec = [0.0] * EMBEDDING_DIMENSIONS
        tokens = re.findall(r"[a-z0-9]+", text.lower()) or ["empty"]
        for tok in tokens:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONS
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [round(v / norm, 6) for v in vec]

    async def embed(self, request: EmbedRequest) -> RawEmbedResult:
        vectors = [self._embed_text(t) for t in request.texts]
        total_tokens = sum(max(1, len(t) // 4) for t in request.texts)
        return RawEmbedResult(
            embeddings=vectors,
            provider="stub",
            model="deterministic-stub-1024",
            total_tokens=total_tokens,
        )


class VoyageRerankProvider:
    """Voyage AI REST /v1/rerank adapter (`rerank-2.5`)."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._settings = settings

    async def rerank(self, request: RerankRequest) -> RawRerankResult:
        if not self._settings.voyage_api_key:
            raise ProviderError("VOYAGE_API_KEY is not configured on gateway.", status_code=503)
        url = f"{self._settings.voyage_base_url.rstrip('/')}/rerank"
        body = {
            "query": request.query,
            "documents": request.documents,
            "model": self._settings.voyage_rerank_model,
            "top_k": min(request.top_k, len(request.documents)),
        }
        headers = {
            "Authorization": f"Bearer {self._settings.voyage_api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise RetryableProviderError(
                f"Voyage rerank transport error: {exc}",
                status_code=503,
            ) from exc

        if resp.status_code in _RETRYABLE_STATUS_CODES:
            raise RetryableProviderError(
                f"Voyage rerank HTTP {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            raise ProviderError(
                f"Voyage rerank HTTP {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )

        data = resp.json()
        items = [
            RerankResultItem(
                index=int(row["index"]),
                relevance_score=float(row["relevance_score"]),
                document=request.documents[int(row["index"])],
            )
            for row in data["data"]
        ]
        total_tokens = int(data.get("usage", {}).get("total_tokens", 0))
        return RawRerankResult(
            results=items,
            provider="voyage",
            model=str(data.get("model", self._settings.voyage_rerank_model)),
            total_tokens=total_tokens,
        )


class NoOpRerankProvider:
    """$0 lexical-overlap deterministic reranker for offline tests and CI."""

    async def rerank(self, request: RerankRequest) -> RawRerankResult:
        q_tokens = set(re.findall(r"[a-z0-9]+", request.query.lower()))
        scored: list[tuple[float, int, str]] = []
        for idx, doc in enumerate(request.documents):
            d_tokens = set(re.findall(r"[a-z0-9]+", doc.lower()))
            overlap = len(q_tokens & d_tokens) / max(1, len(q_tokens))
            # Small tie-breaker preserving original order when scores tie
            score = round(overlap + (1e-4 * (len(request.documents) - idx)), 6)
            scored.append((score, idx, doc))
        scored.sort(key=lambda item: (-item[0], item[1]))
        top = scored[: min(request.top_k, len(scored))]
        return RawRerankResult(
            results=[
                RerankResultItem(index=idx, relevance_score=score, document=doc)
                for score, idx, doc in top
            ],
            provider="noop",
            model="noop-rerank-v1",
            total_tokens=0,
        )


class GatewayRouter:
    """Routes chat, embed, and rerank traffic with retries, jitter, failover, and cost controls."""

    def __init__(
        self,
        settings: GatewaySettings,
        controls: GatewayControls,
        *,
        anthropic_provider: ChatProvider | None = None,
        bedrock_provider: ChatProvider | None = None,
        stub_chat_provider: ChatProvider | None = None,
        voyage_embed_provider: EmbeddingProvider | None = None,
        bedrock_embed_provider: EmbeddingProvider | None = None,
        stub_embed_provider: EmbeddingProvider | None = None,
        voyage_rerank_provider: RerankProvider | None = None,
        noop_rerank_provider: RerankProvider | None = None,
    ) -> None:
        self._settings = settings
        self._controls = controls
        self._chat_providers: dict[str, ChatProvider] = {
            "anthropic": anthropic_provider or AnthropicChatProvider(settings),
            "bedrock": bedrock_provider or BedrockChatProvider(settings),
            "stub": stub_chat_provider or StubChatProvider(),
        }
        self._embed_providers: dict[str, EmbeddingProvider] = {
            "voyage": voyage_embed_provider or VoyageEmbeddingProvider(settings),
            "bedrock_titan": bedrock_embed_provider or BedrockTitanEmbeddingProvider(settings),
            "stub": stub_embed_provider or DeterministicStubEmbeddingProvider(),
        }
        self._rerank_providers: dict[str, RerankProvider] = {
            "voyage": voyage_rerank_provider or VoyageRerankProvider(settings),
            "noop": noop_rerank_provider or NoOpRerankProvider(),
        }

    def _model_for(self, provider: str, tier: Literal["fast", "reasoning"]) -> str:
        if provider == "anthropic":
            return (
                self._settings.anthropic_fast_model
                if tier == "fast"
                else self._settings.anthropic_reasoning_model
            )
        if provider == "bedrock":
            return (
                self._settings.bedrock_fast_model
                if tier == "fast"
                else self._settings.bedrock_reasoning_model
            )
        return f"stub-{tier}"

    async def _call_chat_with_retries(
        self,
        provider_name: str,
        request: ChatRequest,
    ) -> RawChatResult:
        provider = self._chat_providers[provider_name]
        model = self._model_for(provider_name, request.tier)
        attempts = self._settings.max_retries + 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                return await provider.complete(request, model=model)
            except RetryableProviderError as exc:
                last_exc = exc
                if attempt + 1 >= attempts:
                    break
                delay = self._settings.retry_base_delay_seconds * (2**attempt)
                jitter = random.uniform(0.0, delay * 0.25)
                await asyncio.sleep(delay + jitter)
        assert last_exc is not None
        raise last_exc

    async def chat(self, request: ChatRequest) -> ChatResponse:
        """Execute a tier-routed chat request with circuit-breaker failover and budget controls."""
        await self._controls.check_rate_and_budget(
            variant=request.metadata.variant,
            estimated_tokens=_estimate_prompt_tokens(request),
        )
        start = time.perf_counter()
        primary = request.provider_override or self._settings.gateway_chat_provider
        failover = self._settings.gateway_chat_failover_provider
        failover_used = False

        if primary == "anthropic":
            if await self._controls.is_anthropic_circuit_open() and failover != "none":
                failover_used = True
                raw = await self._call_chat_with_retries(failover, request)
            else:
                try:
                    raw = await self._call_chat_with_retries("anthropic", request)
                    await self._controls.record_anthropic_success()
                except RetryableProviderError:
                    failures, tripped = await self._controls.record_anthropic_failure()
                    logger.warning(
                        "Anthropic chat failed (failures=%d tripped=%s); failover=%s",
                        failures,
                        tripped,
                        failover,
                    )
                    if failover == "none":
                        raise
                    failover_used = True
                    raw = await self._call_chat_with_retries(failover, request)
        else:
            raw = await self._call_chat_with_retries(primary, request)

        latency_ms = int((time.perf_counter() - start) * 1000)
        cost_usd = estimate_chat_cost_usd(
            provider=raw.provider,
            tier=request.tier,
            input_tokens=raw.input_tokens,
            output_tokens=raw.output_tokens,
        )
        await self._controls.record_spend(cost_usd=cost_usd, variant=request.metadata.variant)

        return ChatResponse(
            text=raw.text,
            provider=raw.provider,
            model=raw.model,
            tier=request.tier,
            failover_used=failover_used,
            latency_ms=latency_ms,
            usage=TokenUsage(
                input_tokens=raw.input_tokens,
                output_tokens=raw.output_tokens,
                total_tokens=raw.input_tokens + raw.output_tokens,
                estimated_cost_usd=f"{cost_usd:.6f}",
            ),
            metadata=request.metadata,
        )

    async def embed(self, request: EmbedRequest) -> EmbedResponse:
        """Generate 1024-dim embeddings with rate/budget enforcement."""
        est_tokens = sum(max(1, len(t) // 4) for t in request.texts)
        await self._controls.check_rate_and_budget(
            variant=request.metadata.variant,
            estimated_tokens=est_tokens,
        )
        start = time.perf_counter()
        provider_name = request.provider_override or self._settings.gateway_embed_provider
        provider = self._embed_providers[provider_name]
        raw = await provider.embed(request)
        if not raw.embeddings or len(raw.embeddings[0]) != EMBEDDING_DIMENSIONS:
            raise ProviderError(
                f"Embedding provider '{raw.provider}' did not return {EMBEDDING_DIMENSIONS}-dim "
                "vectors.",
                status_code=502,
            )

        latency_ms = int((time.perf_counter() - start) * 1000)
        cost_usd = estimate_embed_cost_usd(provider=raw.provider, total_tokens=raw.total_tokens)
        await self._controls.record_spend(cost_usd=cost_usd, variant=request.metadata.variant)

        return EmbedResponse(
            embeddings=raw.embeddings,
            dimensions=len(raw.embeddings[0]),
            provider=raw.provider,
            model=raw.model,
            latency_ms=latency_ms,
            usage=TokenUsage(
                input_tokens=raw.total_tokens,
                output_tokens=0,
                total_tokens=raw.total_tokens,
                estimated_cost_usd=f"{cost_usd:.6f}",
            ),
            metadata=request.metadata,
        )

    async def rerank(self, request: RerankRequest) -> RerankResponse:
        """Rerank candidate documents with rate/budget enforcement."""
        est_tokens = max(1, (len(request.query) + sum(len(d) for d in request.documents)) // 4)
        await self._controls.check_rate_and_budget(
            variant=request.metadata.variant,
            estimated_tokens=est_tokens,
        )
        start = time.perf_counter()
        provider_name = request.provider_override or self._settings.gateway_rerank_provider
        provider = self._rerank_providers[provider_name]
        raw = await provider.rerank(request)
        latency_ms = int((time.perf_counter() - start) * 1000)
        cost_usd = estimate_rerank_cost_usd(provider=raw.provider, total_tokens=raw.total_tokens)
        await self._controls.record_spend(cost_usd=cost_usd, variant=request.metadata.variant)

        return RerankResponse(
            results=raw.results,
            provider=raw.provider,
            model=raw.model,
            latency_ms=latency_ms,
            usage=TokenUsage(
                input_tokens=raw.total_tokens,
                output_tokens=0,
                total_tokens=raw.total_tokens,
                estimated_cost_usd=f"{cost_usd:.6f}",
            ),
            metadata=request.metadata,
        )
