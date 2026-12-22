"""Configuration and Decimal cost tables for the ClearLedger LLM & RAG Gateway."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_MILLION = Decimal("1000000")

# Exact per-1M-token USD pricing tables (Decimal, zero float drift)
CHAT_PRICING_PER_MTOK: dict[str, tuple[Decimal, Decimal]] = {
    "fast": (Decimal("1.00"), Decimal("5.00")),
    "reasoning": (Decimal("3.00"), Decimal("15.00")),
}

EMBED_PRICING_PER_MTOK: dict[str, Decimal] = {
    "voyage": Decimal("0.12"),
    "bedrock_titan": Decimal("0.02"),
    "stub": Decimal("0.00"),
}

RERANK_PRICING_PER_MTOK: dict[str, Decimal] = {
    "voyage": Decimal("0.05"),
    "noop": Decimal("0.00"),
}


class GatewaySettings(BaseSettings):
    """Runtime settings for the dedicated LLM, embedding, and rerank gateway."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    clearledger_env: str = "local"
    gateway_api_key: str = "clearledger-local-gateway-key"
    redis_url: str = "redis://localhost:20637/0"

    # Provider selection (defaults to $0 deterministic stubs locally when no API keys are set)
    gateway_chat_provider: Literal["anthropic", "bedrock", "stub"] = "stub"
    gateway_chat_failover_provider: Literal["bedrock", "stub", "none"] = "bedrock"
    gateway_embed_provider: Literal["voyage", "bedrock_titan", "stub"] = "stub"
    gateway_rerank_provider: Literal["voyage", "noop"] = "noop"

    # External provider credentials (held exclusively by services/gateway)
    anthropic_api_key: str = ""
    voyage_api_key: str = ""
    voyage_base_url: str = "https://api.voyageai.com/v1"
    aws_region: str = "us-east-2"

    # Pinned default model IDs (all env-overridable)
    anthropic_fast_model: str = "claude-haiku-4-5-20251001"
    anthropic_reasoning_model: str = "claude-sonnet-4-6"
    bedrock_fast_model: str = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    bedrock_reasoning_model: str = "us.anthropic.claude-sonnet-4-6"
    voyage_embed_model: str = "voyage-finance-2"
    bedrock_embed_model: str = "amazon.titan-embed-text-v2:0"
    voyage_rerank_model: str = "rerank-2.5"

    # Retry, circuit-breaker, rate-limit, and daily budget controls
    max_retries: int = 2
    retry_base_delay_seconds: float = 0.25
    circuit_failure_threshold: int = 3
    circuit_open_seconds: int = 60
    rpm_limit: int = 120
    tpm_limit: int = 120000
    daily_budget_usd: Decimal = Decimal("5.000000")
    shadow_shed_ratio: Decimal = Decimal("0.80")

    @property
    def shadow_shed_threshold_usd(self) -> Decimal:
        """Daily spend threshold at which Challenger shadow traffic is shed first."""
        return (self.daily_budget_usd * self.shadow_shed_ratio).quantize(Decimal("0.000001"))


def estimate_chat_cost_usd(
    *,
    provider: str,
    tier: Literal["fast", "reasoning"],
    input_tokens: int,
    output_tokens: int,
) -> Decimal:
    """Compute Decimal USD cost for a chat completion."""
    if provider == "stub":
        return Decimal("0.000000")
    in_rate, out_rate = CHAT_PRICING_PER_MTOK[tier]
    cost = (Decimal(input_tokens) * in_rate + Decimal(output_tokens) * out_rate) / _MILLION
    return cost.quantize(Decimal("0.000001"))


def estimate_embed_cost_usd(*, provider: str, total_tokens: int) -> Decimal:
    """Compute Decimal USD cost for an embedding batch."""
    rate = EMBED_PRICING_PER_MTOK.get(provider, Decimal("0.00"))
    return ((Decimal(total_tokens) * rate) / _MILLION).quantize(Decimal("0.000001"))


def estimate_rerank_cost_usd(*, provider: str, total_tokens: int) -> Decimal:
    """Compute Decimal USD cost for a rerank request."""
    rate = RERANK_PRICING_PER_MTOK.get(provider, Decimal("0.00"))
    return ((Decimal(total_tokens) * rate) / _MILLION).quantize(Decimal("0.000001"))
