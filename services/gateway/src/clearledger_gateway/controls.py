"""Redis-backed circuit breaker, RPM/TPM rate limiter, and exact Decimal USD spend tracker."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

import redis.asyncio as aioredis

from clearledger_gateway.config import GatewaySettings

_MICRO_USD_SCALE = Decimal("1000000")


class GatewayControlError(Exception):
    """Base error raised when a gateway guardrail blocks a request."""

    def __init__(self, message: str, *, retry_after_seconds: int = 30, shed: bool = False) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.shed = shed


class RateLimitExceededError(GatewayControlError):
    """Raised when RPM or TPM limits are exceeded."""


class BudgetExceededError(GatewayControlError):
    """Raised when daily USD budget cap or shadow load-shed threshold is exceeded."""


@dataclass(frozen=True)
class ControlSnapshot:
    """Current circuit-breaker and daily spend state for observability."""

    anthropic_circuit_state: str
    anthropic_consecutive_failures: int
    daily_spend_usd: Decimal
    redis_connected: bool


class ControlBackend(Protocol):
    """Minimal async key/counter operations for Redis or in-memory test store."""

    async def incr_by(self, key: str, amount: int, ttl_seconds: int) -> int: ...
    async def get_int(self, key: str) -> int: ...
    async def set_flag(self, key: str, value: str, ttl_seconds: int) -> None: ...
    async def exists(self, key: str) -> bool: ...
    async def delete(self, *keys: str) -> None: ...
    async def ping(self) -> bool: ...
    async def aclose(self) -> None: ...


class RedisControlBackend:
    """Production async Redis backend using integer micro-dollar counters."""

    def __init__(self, client: aioredis.Redis) -> None:
        self._client = client

    async def incr_by(self, key: str, amount: int, ttl_seconds: int) -> int:
        pipe = self._client.pipeline()
        pipe.incrby(key, amount)
        pipe.expire(key, ttl_seconds, nx=True)
        results = await pipe.execute()
        return int(results[0])

    async def get_int(self, key: str) -> int:
        raw = await self._client.get(key)
        return int(raw) if raw is not None else 0

    async def set_flag(self, key: str, value: str, ttl_seconds: int) -> None:
        await self._client.set(key, value, ex=ttl_seconds)

    async def exists(self, key: str) -> bool:
        return bool(await self._client.exists(key))

    async def delete(self, *keys: str) -> None:
        if keys:
            await self._client.delete(*keys)

    async def ping(self) -> bool:
        try:
            return bool(await self._client.ping())
        except Exception:
            return False

    async def aclose(self) -> None:
        await self._client.aclose()


class MemoryControlBackend:
    """In-memory async control backend with TTL expiry for offline unit tests."""

    def __init__(self) -> None:
        self._ints: dict[str, tuple[int, float]] = {}
        self._flags: dict[str, tuple[str, float]] = {}

    def _prune(self, key: str) -> None:
        now = time.monotonic()
        if key in self._ints and self._ints[key][1] <= now:
            del self._ints[key]
        if key in self._flags and self._flags[key][1] <= now:
            del self._flags[key]

    async def incr_by(self, key: str, amount: int, ttl_seconds: int) -> int:
        self._prune(key)
        now = time.monotonic()
        current, expiry = self._ints.get(key, (0, now + ttl_seconds))
        updated = current + amount
        self._ints[key] = (updated, expiry)
        return updated

    async def get_int(self, key: str) -> int:
        self._prune(key)
        return self._ints.get(key, (0, 0.0))[0]

    async def set_flag(self, key: str, value: str, ttl_seconds: int) -> None:
        self._flags[key] = (value, time.monotonic() + ttl_seconds)

    async def exists(self, key: str) -> bool:
        self._prune(key)
        return key in self._flags or key in self._ints

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self._ints.pop(key, None)
            self._flags.pop(key, None)

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class GatewayControls:
    """Enforces circuit-breaker state, RPM/TPM limits, and daily USD spend caps."""

    def __init__(
        self,
        settings: GatewaySettings,
        backend: ControlBackend,
        *,
        key_prefix: str = "clearledger:gw",
    ) -> None:
        self._settings = settings
        self._backend = backend
        self._prefix = key_prefix

    def _today_utc(self) -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d")

    def _minute_bucket(self) -> int:
        return int(time.time() // 60)

    def _spend_key(self, day: str) -> str:
        return f"{self._prefix}:spend_microusd:{day}"

    def _variant_spend_key(self, day: str, variant: str) -> str:
        return f"{self._prefix}:spend_microusd:{day}:{variant}"

    def _cb_open_key(self) -> str:
        return f"{self._prefix}:cb:anthropic:open"

    def _cb_fail_key(self) -> str:
        return f"{self._prefix}:cb:anthropic:failures"

    async def check_rate_and_budget(self, *, variant: str, estimated_tokens: int) -> None:
        """Verify daily USD budget (shedding Challenger first) and 1-minute RPM/TPM caps."""
        day = self._today_utc()
        current_micro = await self._backend.get_int(self._spend_key(day))
        current_usd = (Decimal(current_micro) / _MICRO_USD_SCALE).quantize(Decimal("0.000001"))

        if variant == "challenger" and current_usd >= self._settings.shadow_shed_threshold_usd:
            raise BudgetExceededError(
                (
                    f"Shadow traffic shed: daily spend ${current_usd} reached "
                    f"threshold ${self._settings.shadow_shed_threshold_usd}."
                ),
                retry_after_seconds=300,
                shed=True,
            )

        if current_usd >= self._settings.daily_budget_usd:
            raise BudgetExceededError(
                (
                    f"Daily gateway USD budget cap (${self._settings.daily_budget_usd}) "
                    f"reached (${current_usd})."
                ),
                retry_after_seconds=300,
                shed=False,
            )

        bucket = self._minute_bucket()
        rpm_key = f"{self._prefix}:rpm:{bucket}"
        rpm_count = await self._backend.incr_by(rpm_key, 1, ttl_seconds=120)
        if rpm_count > self._settings.rpm_limit:
            raise RateLimitExceededError(
                f"Gateway RPM limit exceeded ({rpm_count}/{self._settings.rpm_limit}).",
                retry_after_seconds=15,
            )

        tpm_key = f"{self._prefix}:tpm:{bucket}"
        tokens_to_reserve = max(1, estimated_tokens)
        tpm_count = await self._backend.incr_by(tpm_key, tokens_to_reserve, ttl_seconds=120)
        if tpm_count > self._settings.tpm_limit:
            raise RateLimitExceededError(
                f"Gateway TPM limit exceeded ({tpm_count}/{self._settings.tpm_limit}).",
                retry_after_seconds=15,
            )

    async def record_spend(self, *, cost_usd: Decimal, variant: str) -> Decimal:
        """Accumulate exact micro-dollar spend in Redis and return updated daily USD total."""
        micro = int((cost_usd * _MICRO_USD_SCALE).to_integral_value())
        day = self._today_utc()
        if micro > 0:
            total_micro = await self._backend.incr_by(
                self._spend_key(day), micro, ttl_seconds=172800
            )
            await self._backend.incr_by(
                self._variant_spend_key(day, variant), micro, ttl_seconds=172800
            )
        else:
            total_micro = await self._backend.get_int(self._spend_key(day))
        return (Decimal(total_micro) / _MICRO_USD_SCALE).quantize(Decimal("0.000001"))

    async def is_anthropic_circuit_open(self) -> bool:
        """Return True when the Anthropic Direct circuit breaker is open."""
        return await self._backend.exists(self._cb_open_key())

    async def record_anthropic_failure(self) -> tuple[int, bool]:
        """Increment Anthropic failure count and trip the circuit breaker if threshold is met."""
        failures = await self._backend.incr_by(
            self._cb_fail_key(),
            1,
            ttl_seconds=max(self._settings.circuit_open_seconds * 2, 120),
        )
        tripped = failures >= self._settings.circuit_failure_threshold
        if tripped:
            await self._backend.set_flag(
                self._cb_open_key(),
                "open",
                ttl_seconds=self._settings.circuit_open_seconds,
            )
        return failures, tripped

    async def record_anthropic_success(self) -> None:
        """Reset Anthropic consecutive failures and close the circuit breaker."""
        await self._backend.delete(self._cb_fail_key(), self._cb_open_key())

    async def snapshot(self) -> ControlSnapshot:
        """Return current circuit-breaker state, daily spend, and Redis health."""
        day = self._today_utc()
        is_open = await self.is_anthropic_circuit_open()
        failures = await self._backend.get_int(self._cb_fail_key())
        spend_micro = await self._backend.get_int(self._spend_key(day))
        connected = await self._backend.ping()
        return ControlSnapshot(
            anthropic_circuit_state="open" if is_open else "closed",
            anthropic_consecutive_failures=failures,
            daily_spend_usd=(Decimal(spend_micro) / _MICRO_USD_SCALE).quantize(Decimal("0.000001")),
            redis_connected=connected,
        )

    async def aclose(self) -> None:
        await self._backend.aclose()
