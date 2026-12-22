"""Unit and live Redis integration tests for the ClearLedger LLM & RAG Gateway."""

from __future__ import annotations

import math
import os
from decimal import Decimal
from uuid import uuid4

import anyio
import httpx
import pytest
import redis.asyncio as aioredis
from fastapi.testclient import TestClient

from clearledger_core.gateway_client import (
    ChatMessage,
    ChatRequest,
    EmbedRequest,
    GatewayClient,
    GatewayClientSettings,
    GatewayTraceMetadata,
    RerankRequest,
)
from clearledger_gateway.config import GatewaySettings
from clearledger_gateway.controls import MemoryControlBackend
from clearledger_gateway.main import create_gateway_app
from clearledger_gateway.providers import RawChatResult, RetryableProviderError


class _AlwaysFailAnthropic:
    """Simulated Anthropic outage returning 429/529 retryable errors."""

    def __init__(self, status_code: int = 529) -> None:
        self.calls = 0
        self.status_code = status_code

    async def complete(self, request: ChatRequest, *, model: str) -> RawChatResult:
        self.calls += 1
        raise RetryableProviderError(
            f"Simulated Anthropic HTTP {self.status_code} overload",
            status_code=self.status_code,
        )


class _MockBedrock:
    """Simulated AWS Bedrock failover responder with configurable token counts."""

    def __init__(self, *, input_tokens: int = 1000, output_tokens: int = 200) -> None:
        self.calls = 0
        self.last_model = ""
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens

    async def complete(self, request: ChatRequest, *, model: str) -> RawChatResult:
        self.calls += 1
        self.last_model = model
        return RawChatResult(
            text=f"bedrock-ok:{request.tier}:{model}",
            provider="bedrock",
            model=model,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
        )


def test_gateway_enforces_api_key_and_serves_zero_cost_stubs() -> None:
    cfg = GatewaySettings(
        gateway_api_key="unit-test-secret",
        gateway_chat_provider="stub",
        gateway_embed_provider="stub",
        gateway_rerank_provider="noop",
    )
    app = create_gateway_app(gateway_settings=cfg, control_backend=MemoryControlBackend())
    headers = {"X-Gateway-Key": "unit-test-secret"}

    with TestClient(app) as client:
        # Missing or bad key rejected on all /v1/* endpoints
        assert client.get("/v1/status").status_code == 401
        assert client.get("/v1/status", headers={"X-Gateway-Key": "wrong"}).status_code == 401
        assert (
            client.post(
                "/v1/chat",
                json={"messages": [{"role": "user", "content": "hi"}]},
            ).status_code
            == 401
        )

        # /healthz remains open for load balancer checks
        assert client.get("/healthz").status_code == 200

        # Chat stub returns $0.00 and propagates trace metadata headers
        chat_resp = client.post(
            "/v1/chat",
            headers={**headers, "X-LangSmith-Trace-Id": "ls-trace-123"},
            json={
                "tier": "reasoning",
                "messages": [{"role": "user", "content": "Investigate PO price variance."}],
                "metadata": {"entity_code": "US-HQ", "exception_id": "exc-1"},
            },
        )
        assert chat_resp.status_code == 200
        assert chat_resp.headers["X-Gateway-Provider"] == "stub"
        assert chat_resp.headers["X-Gateway-Failover"] == "false"
        assert chat_resp.headers["X-Gateway-Cost-USD"] == "0.000000"
        chat_data = chat_resp.json()
        assert chat_data["metadata"]["langsmith_trace_id"] == "ls-trace-123"
        assert chat_data["metadata"]["entity_code"] == "US-HQ"

        # Embed stub returns normalized 1024-dim deterministic vectors
        embed_resp = client.post(
            "/v1/embed",
            headers=headers,
            json={
                "texts": ["MSA fuel surcharge cap $250", "MSA fuel surcharge cap $250"],
                "input_type": "document",
            },
        )
        assert embed_resp.status_code == 200
        embed_data = embed_resp.json()
        assert embed_data["dimensions"] == 1024
        assert embed_data["embeddings"][0] == embed_data["embeddings"][1]
        norm = math.sqrt(sum(v * v for v in embed_data["embeddings"][0]))
        assert abs(norm - 1.0) < 1e-4

        # Rerank stub orders highest lexical overlap first
        rerank_resp = client.post(
            "/v1/rerank",
            headers=headers,
            json={
                "query": "fuel surcharge cap",
                "documents": [
                    "General office stationery rules.",
                    "Freight fuel surcharge cap is $250 per shipment.",
                ],
                "top_k": 2,
            },
        )
        assert rerank_resp.status_code == 200
        results = rerank_resp.json()["results"]
        assert results[0]["index"] == 1

        # GatewayClient works seamlessly over ASGI transport
        async def _verify_client() -> None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://gw") as hc:
                gw_client = GatewayClient(
                    GatewayClientSettings(
                        gateway_url="http://gw", gateway_api_key="unit-test-secret"
                    ),
                    http_client=hc,
                )
                c_out = await gw_client.chat(
                    ChatRequest(
                        tier="fast",
                        messages=[ChatMessage(role="user", content="Ping")],
                        metadata=GatewayTraceMetadata(entity_code="EU-SUB"),
                    )
                )
                assert c_out.provider == "stub"
                e_out = await gw_client.embed(EmbedRequest(texts=["alpha"]))
                assert e_out.dimensions == 1024
                r_out = await gw_client.rerank(
                    RerankRequest(query="alpha", documents=["beta", "alpha"])
                )
                assert r_out.results[0].index == 1
                st = await gw_client.status()
                assert st.daily_spend_usd == "0.000000"
                assert st.redis_connected is True

        anyio.run(_verify_client)


def test_gateway_retries_and_fails_over_from_anthropic_to_bedrock_with_circuit_breaker() -> None:
    cfg = GatewaySettings(
        gateway_api_key="cb-secret",
        gateway_chat_provider="anthropic",
        gateway_chat_failover_provider="bedrock",
        max_retries=1,
        retry_base_delay_seconds=0.001,
        circuit_failure_threshold=2,
        circuit_open_seconds=60,
    )
    failing_anthropic = _AlwaysFailAnthropic(status_code=529)
    mock_bedrock = _MockBedrock()
    app = create_gateway_app(
        gateway_settings=cfg,
        control_backend=MemoryControlBackend(),
        anthropic_provider=failing_anthropic,
        bedrock_provider=mock_bedrock,
    )
    headers = {"X-Gateway-Key": "cb-secret"}

    with TestClient(app) as client:
        # Call 1: retries Anthropic (2 attempts), fails over to Bedrock; circuit still closed (1/2)
        r1 = client.post(
            "/v1/chat",
            headers=headers,
            json={"tier": "reasoning", "messages": [{"role": "user", "content": "Case 1"}]},
        )
        assert r1.status_code == 200
        assert r1.json()["provider"] == "bedrock"
        assert r1.json()["model"] == cfg.bedrock_reasoning_model
        assert r1.json()["failover_used"] is True
        assert r1.headers["X-Gateway-Failover"] == "true"
        assert failing_anthropic.calls == 2
        assert (
            client.get("/v1/status", headers=headers).json()["anthropic_circuit_state"] == "closed"
        )

        # Call 2: retries Anthropic again (total 4 attempts), hits threshold=2 -> trips circuit open
        r2 = client.post(
            "/v1/chat",
            headers=headers,
            json={"tier": "fast", "messages": [{"role": "user", "content": "Case 2"}]},
        )
        assert r2.status_code == 200
        assert r2.json()["model"] == cfg.bedrock_fast_model
        assert failing_anthropic.calls == 4
        st2 = client.get("/v1/status", headers=headers).json()
        assert st2["anthropic_circuit_state"] == "open"
        assert st2["anthropic_consecutive_failures"] == 2

        # Call 3: circuit open -> bypasses Anthropic (still 4 calls!) straight to Bedrock
        r3 = client.post(
            "/v1/chat",
            headers=headers,
            json={"tier": "fast", "messages": [{"role": "user", "content": "Case 3"}]},
        )
        assert r3.status_code == 200
        assert r3.json()["provider"] == "bedrock"
        assert r3.json()["failover_used"] is True
        assert failing_anthropic.calls == 4
        assert mock_bedrock.calls == 3


def test_gateway_daily_budget_sheds_shadow_first_then_blocks_live_and_enforces_rpm() -> None:
    # Cost per reasoning call with 10k in / 1k out = $0.030 + $0.015 = $0.045000
    cfg = GatewaySettings(
        gateway_api_key="budget-secret",
        gateway_chat_provider="bedrock",
        daily_budget_usd=Decimal("0.050000"),
        shadow_shed_ratio=Decimal("0.80"),  # Shadow sheds at $0.040000
        rpm_limit=10,
        tpm_limit=100000,
    )
    app = create_gateway_app(
        gateway_settings=cfg,
        control_backend=MemoryControlBackend(),
        bedrock_provider=_MockBedrock(input_tokens=10000, output_tokens=1000),
    )
    headers = {"X-Gateway-Key": "budget-secret"}

    with TestClient(app) as client:
        # Call 1 (live champion): succeeds, daily spend becomes $0.045000
        r1 = client.post(
            "/v1/chat",
            headers=headers,
            json={
                "tier": "reasoning",
                "messages": [{"role": "user", "content": "Live 1"}],
                "metadata": {"variant": "champion"},
            },
        )
        assert r1.status_code == 200
        assert r1.json()["usage"]["estimated_cost_usd"] == "0.045000"

        # Call 2 (shadow challenger): shed at >= $0.040000 to protect live budget
        r2 = client.post(
            "/v1/chat",
            headers=headers,
            json={
                "tier": "reasoning",
                "messages": [{"role": "user", "content": "Shadow 1"}],
                "metadata": {"variant": "challenger"},
            },
        )
        assert r2.status_code == 429
        assert r2.headers.get("X-Budget-Shed") == "challenger"

        # Call 3 (live champion): still allowed because $0.045 < $0.050 (spend rises to $0.090)
        r3 = client.post(
            "/v1/chat",
            headers=headers,
            json={
                "tier": "reasoning",
                "messages": [{"role": "user", "content": "Live 2"}],
                "metadata": {"variant": "champion"},
            },
        )
        assert r3.status_code == 200

        # Call 4 (live champion): now blocked because $0.090 >= $0.050 daily budget cap
        r4 = client.post(
            "/v1/chat",
            headers=headers,
            json={
                "tier": "reasoning",
                "messages": [{"role": "user", "content": "Live 3"}],
                "metadata": {"variant": "champion"},
            },
        )
        assert r4.status_code == 429
        assert "Retry-After" in r4.headers

    # Separate RPM limit check
    rpm_cfg = GatewaySettings(
        gateway_api_key="rpm-secret",
        gateway_chat_provider="stub",
        rpm_limit=2,
    )
    rpm_app = create_gateway_app(gateway_settings=rpm_cfg, control_backend=MemoryControlBackend())
    with TestClient(rpm_app) as client:
        for _ in range(2):
            ok = client.post(
                "/v1/chat",
                headers={"X-Gateway-Key": "rpm-secret"},
                json={"messages": [{"role": "user", "content": "ping"}]},
            )
            assert ok.status_code == 200
        blocked = client.post(
            "/v1/chat",
            headers={"X-Gateway-Key": "rpm-secret"},
            json={"messages": [{"role": "user", "content": "ping 3"}]},
        )
        assert blocked.status_code == 429


def test_live_gateway_against_redis_circuit_breaker_and_spend_persistence() -> None:
    redis_url = os.getenv("CLEARLEDGER_TEST_REDIS_URL")
    if not redis_url:
        pytest.skip("Set CLEARLEDGER_TEST_REDIS_URL to run live Redis gateway integration tests.")

    # Isolate Redis keys per test run via a dedicated database or clean flush
    async def _flush() -> None:
        client = aioredis.from_url(redis_url, decode_responses=True)
        try:
            await client.flushdb()
        finally:
            await client.aclose()

    anyio.run(_flush)

    cfg = GatewaySettings(
        gateway_api_key=f"live-redis-{uuid4().hex}",
        redis_url=redis_url,
        gateway_chat_provider="anthropic",
        gateway_chat_failover_provider="bedrock",
        max_retries=1,
        retry_base_delay_seconds=0.001,
        circuit_failure_threshold=2,
        circuit_open_seconds=60,
        daily_budget_usd=Decimal("0.100000"),
        shadow_shed_ratio=Decimal("0.80"),
    )
    failing_anthropic = _AlwaysFailAnthropic(status_code=429)
    mock_bedrock = _MockBedrock(input_tokens=10000, output_tokens=1000)  # $0.045/call
    app = create_gateway_app(
        gateway_settings=cfg,
        anthropic_provider=failing_anthropic,
        bedrock_provider=mock_bedrock,
    )
    headers = {"X-Gateway-Key": cfg.gateway_api_key}

    with TestClient(app) as client:
        # 2 failing calls trip circuit breaker in live Redis and record $0.090000 spend
        for idx in range(2):
            resp = client.post(
                "/v1/chat",
                headers=headers,
                json={
                    "tier": "reasoning",
                    "messages": [{"role": "user", "content": f"Redis drill {idx}"}],
                },
            )
            assert resp.status_code == 200
            assert resp.json()["failover_used"] is True

        st = client.get("/v1/status", headers=headers).json()
        assert st["redis_connected"] is True
        assert st["anthropic_circuit_state"] == "open"
        assert st["daily_spend_usd"] == "0.090000"

        # Challenger shadow call is shed (>= $0.080 threshold), while live champion still passes
        shadow_resp = client.post(
            "/v1/chat",
            headers=headers,
            json={
                "tier": "reasoning",
                "messages": [{"role": "user", "content": "Shadow"}],
                "metadata": {"variant": "challenger"},
            },
        )
        assert shadow_resp.status_code == 429
        assert shadow_resp.headers.get("X-Budget-Shed") == "challenger"

        # Live champion bypasses Anthropic via open Redis circuit and succeeds directly on Bedrock
        calls_before = failing_anthropic.calls
        live_resp = client.post(
            "/v1/chat",
            headers=headers,
            json={
                "tier": "reasoning",
                "messages": [{"role": "user", "content": "Live after CB open"}],
                "metadata": {"variant": "champion"},
            },
        )
        assert live_resp.status_code == 200
        assert failing_anthropic.calls == calls_before
