"""Per-provider circuit breaker finite state machine with EWMA latency tracking."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from aegisgate.domain.enums import CircuitState, ProviderName


def _provider_key(provider: ProviderName | str) -> str:
    if isinstance(provider, ProviderName):
        return provider.value
    return provider.strip().lower()


@dataclass(slots=True)
class CircuitStats:
    """Mutable health, failure, and EWMA latency metrics for one provider."""

    provider: str
    state: CircuitState = CircuitState.CLOSED
    failure_count: int = 0
    total_failures: int = 0
    success_count: int = 0
    ewma_latency_ms: float = 0.0
    opened_at: float | None = None
    last_failure_at: float | None = None
    last_success_at: float | None = None


class CircuitBreakerRegistry:
    """Registry managing CLOSED -> OPEN -> HALF_OPEN -> CLOSED circuits per provider."""

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_seconds: float = 30.0,
        ewma_alpha: float = 0.25,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._failure_threshold = max(1, failure_threshold)
        recovery_val = float(recovery_seconds)
        if not math.isfinite(recovery_val) or recovery_val < 0.0:
            raise ValueError("recovery_seconds must be a finite non-negative number")
        alpha_val = float(ewma_alpha)
        if not math.isfinite(alpha_val) or not (0.0 < alpha_val <= 1.0):
            raise ValueError("ewma_alpha must be a finite number in (0, 1]")
        self._recovery_seconds = recovery_val
        self._ewma_alpha = alpha_val
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self._stats: dict[str, CircuitStats] = {
            provider.value: CircuitStats(provider=provider.value) for provider in ProviderName
        }

    def _ensure(self, provider: ProviderName | str) -> CircuitStats:
        key = _provider_key(provider)
        stats = self._stats.get(key)
        if stats is None:
            stats = CircuitStats(provider=key)
            self._stats[key] = stats
        return stats

    def allow_request(self, provider: ProviderName | str) -> bool:
        """Return True if a request is permitted, transitioning expired OPEN to HALF_OPEN."""
        stats = self._ensure(provider)
        if stats.state == CircuitState.CLOSED:
            return True
        if stats.state == CircuitState.HALF_OPEN:
            return True
        # Circuit is OPEN: check if recovery window has elapsed
        now = self._clock()
        if stats.opened_at is not None and (now - stats.opened_at) >= self._recovery_seconds:
            stats.state = CircuitState.HALF_OPEN
            return True
        return False

    def record_success(
        self,
        provider: ProviderName | str,
        latency_ms: float,
    ) -> CircuitStats:
        """Record a successful upstream call, closing the circuit and updating EWMA latency."""
        stats = self._ensure(provider)
        now = self._clock()
        stats.success_count += 1
        stats.failure_count = 0
        stats.opened_at = None
        stats.last_success_at = now
        stats.state = CircuitState.CLOSED

        raw_sample = float(latency_ms)
        if not math.isfinite(raw_sample):
            return stats
        sample = max(0.0, raw_sample)
        if stats.ewma_latency_ms <= 0.0:
            stats.ewma_latency_ms = round(sample, 3)
        else:
            updated = self._ewma_alpha * sample + (1.0 - self._ewma_alpha) * stats.ewma_latency_ms
            stats.ewma_latency_ms = round(updated, 3)
        return stats

    def record_failure(self, provider: ProviderName | str) -> CircuitStats:
        """Record an upstream transient failure, opening the circuit when threshold is reached."""
        stats = self._ensure(provider)
        now = self._clock()
        stats.failure_count += 1
        stats.total_failures += 1
        stats.last_failure_at = now

        if stats.state == CircuitState.HALF_OPEN or stats.failure_count >= self._failure_threshold:
            stats.state = CircuitState.OPEN
            stats.opened_at = now
        return stats

    def trip(self, provider: ProviderName | str) -> CircuitStats:
        """Manually force a provider's circuit into the OPEN state."""
        stats = self._ensure(provider)
        now = self._clock()
        stats.state = CircuitState.OPEN
        stats.opened_at = now
        stats.failure_count = max(stats.failure_count, self._failure_threshold)
        return stats

    def reset(self, provider: ProviderName | str) -> CircuitStats:
        """Manually reset a provider's circuit back to CLOSED."""
        stats = self._ensure(provider)
        stats.state = CircuitState.CLOSED
        stats.failure_count = 0
        stats.opened_at = None
        return stats

    def reset_all(self) -> None:
        """Reset all tracked provider circuits to CLOSED."""
        for stats in self._stats.values():
            stats.state = CircuitState.CLOSED
            stats.failure_count = 0
            stats.opened_at = None

    def get_stats(self, provider: ProviderName | str) -> CircuitStats:
        """Return the live CircuitStats for the given provider."""
        return self._ensure(provider)

    def snapshot(self) -> dict[str, CircuitStats]:
        """Return a shallow mapping of provider names to their CircuitStats."""
        return dict(self._stats)
