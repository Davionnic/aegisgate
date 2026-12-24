"""Health-aware, latency-aware, cost-aware, and canary provider selector."""

from __future__ import annotations

import math
import random

from aegisgate.domain.enums import ProviderName, RoutingStrategy
from aegisgate.providers.pricing import provider_unit_cost
from aegisgate.providers.registry import ProviderRegistry
from aegisgate.routing.circuit_breaker import CircuitBreakerRegistry


class SmartRouter:
    """Orders eligible upstream providers according to a RoutingStrategy."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng if rng is not None else random.Random()

    def order_candidates(
        self,
        strategy: RoutingStrategy,
        primary: ProviderName,
        fallback_chain: list[ProviderName],
        circuit_registry: CircuitBreakerRegistry,
        provider_registry: ProviderRegistry,
        weights: dict[str, float] | None = None,
        enabled_providers: set[str] | None = None,
    ) -> list[ProviderName]:
        """Return ordered healthy provider candidates for failover execution."""
        deduped: list[ProviderName] = []
        seen: set[ProviderName] = set()
        for candidate in [primary, *fallback_chain]:
            if candidate not in seen:
                seen.add(candidate)
                deduped.append(candidate)

        if enabled_providers is not None:
            deduped = [p for p in deduped if p.value in enabled_providers]

        healthy = [p for p in deduped if circuit_registry.allow_request(p)]
        if len(healthy) <= 1:
            return healthy

        if strategy == RoutingStrategy.PRIORITY:
            return healthy

        if strategy == RoutingStrategy.LOWEST_LATENCY:
            indexed = list(enumerate(healthy))
            indexed.sort(
                key=lambda item: (
                    circuit_registry.get_stats(item[1]).ewma_latency_ms
                    if circuit_registry.get_stats(item[1]).ewma_latency_ms > 0.0
                    else float("inf"),
                    item[0],
                )
            )
            return [provider for _, provider in indexed]

        if strategy == RoutingStrategy.LOWEST_COST:
            indexed = list(enumerate(healthy))
            indexed.sort(
                key=lambda item: (
                    provider_unit_cost(item[1], provider_registry.default_model_for(item[1])),
                    item[0],
                )
            )
            return [provider for _, provider in indexed]

        if strategy == RoutingStrategy.WEIGHTED_CANARY:
            weight_map = weights or {}
            candidate_weights = []
            for p in healthy:
                try:
                    w = float(weight_map.get(p.value, 0.0))
                except (TypeError, ValueError):
                    w = 0.0
                candidate_weights.append(w if math.isfinite(w) and w > 0.0 else 0.0)
            if sum(candidate_weights) <= 0.0:
                return healthy
            chosen = self._rng.choices(healthy, weights=candidate_weights, k=1)[0]
            remaining = [p for p in healthy if p != chosen]
            return [chosen, *remaining]

        return healthy
