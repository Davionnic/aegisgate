"""Tests for circuit breakers, smart routing strategies, chaos providers, and failover."""

from __future__ import annotations

import random

import pytest

from aegisgate.config import Settings
from aegisgate.domain.enums import CircuitState, ProviderName, RoutingStrategy
from aegisgate.domain.types import (
    ChatTurn,
    InternalChatRequest,
    ProviderTransientError,
)
from aegisgate.providers.registry import ProviderRegistry
from aegisgate.routing.circuit_breaker import CircuitBreakerRegistry
from aegisgate.routing.executor import FailoverExecutor
from aegisgate.routing.selector import SmartRouter


class _FakeClock:
    def __init__(self, initial: float = 100.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_request(
    prompt: str = "Explain semantic caching latency benefits.",
    *,
    model: str = "aegis-auto",
    stream: bool = False,
) -> InternalChatRequest:
    return InternalChatRequest(
        trace_id="trace_test_001",
        tenant_id="tenant_demo",
        key_id="key_demo",
        policy_slug="balanced-prod",
        model=model,
        messages=[ChatTurn(role="user", content=prompt)],
        stream=stream,
    )


def _make_registry() -> ProviderRegistry:
    settings = Settings(
        OPENAI_API_KEY=None,
        GROQ_API_KEY=None,
        ANTHROPIC_API_KEY=None,
        GEMINI_API_KEY=None,
    )
    return ProviderRegistry(settings)


def test_circuit_breaker_closed_open_half_open_closed_lifecycle() -> None:
    clock = _FakeClock(1000.0)
    cb = CircuitBreakerRegistry(failure_threshold=3, recovery_seconds=30.0, clock=clock)

    assert cb.allow_request(ProviderName.GROQ) is True
    assert cb.get_stats(ProviderName.GROQ).state == CircuitState.CLOSED

    cb.record_failure(ProviderName.GROQ)
    cb.record_failure(ProviderName.GROQ)
    assert cb.get_stats(ProviderName.GROQ).state == CircuitState.CLOSED
    assert cb.allow_request(ProviderName.GROQ) is True

    # 3rd consecutive failure trips circuit to OPEN
    cb.record_failure(ProviderName.GROQ)
    assert cb.get_stats(ProviderName.GROQ).state == CircuitState.OPEN
    assert cb.allow_request(ProviderName.GROQ) is False

    # Before recovery window expires, circuit remains OPEN
    clock.advance(29.0)
    assert cb.allow_request(ProviderName.GROQ) is False
    assert cb.get_stats(ProviderName.GROQ).state == CircuitState.OPEN

    # After recovery window elapses, allow_request transitions to HALF_OPEN
    clock.advance(2.0)
    assert cb.allow_request(ProviderName.GROQ) is True
    assert cb.get_stats(ProviderName.GROQ).state == CircuitState.HALF_OPEN

    # Probe success closes the circuit and resets failure count
    cb.record_success(ProviderName.GROQ, latency_ms=42.0)
    stats = cb.get_stats(ProviderName.GROQ)
    assert stats.state == CircuitState.CLOSED
    assert stats.failure_count == 0
    assert stats.success_count == 1


def test_circuit_breaker_half_open_probe_failure_reopens() -> None:
    clock = _FakeClock(500.0)
    cb = CircuitBreakerRegistry(failure_threshold=2, recovery_seconds=10.0, clock=clock)

    cb.record_failure(ProviderName.OPENAI)
    cb.record_failure(ProviderName.OPENAI)
    assert cb.get_stats(ProviderName.OPENAI).state == CircuitState.OPEN

    clock.advance(11.0)
    assert cb.allow_request(ProviderName.OPENAI) is True
    assert cb.get_stats(ProviderName.OPENAI).state == CircuitState.HALF_OPEN

    cb.record_failure(ProviderName.OPENAI)
    assert cb.get_stats(ProviderName.OPENAI).state == CircuitState.OPEN
    assert cb.allow_request(ProviderName.OPENAI) is False


def test_circuit_breaker_manual_trip_reset_and_ewma_latency() -> None:
    cb = CircuitBreakerRegistry(failure_threshold=3, recovery_seconds=30.0)

    cb.record_success(ProviderName.ANTHROPIC, latency_ms=100.0)
    assert cb.get_stats(ProviderName.ANTHROPIC).ewma_latency_ms == pytest.approx(100.0)

    # EWMA with alpha=0.25: 0.25 * 200 + 0.75 * 100 = 125.0
    cb.record_success(ProviderName.ANTHROPIC, latency_ms=200.0)
    assert cb.get_stats(ProviderName.ANTHROPIC).ewma_latency_ms == pytest.approx(125.0)

    cb.trip(ProviderName.ANTHROPIC)
    assert cb.get_stats(ProviderName.ANTHROPIC).state == CircuitState.OPEN
    assert cb.allow_request(ProviderName.ANTHROPIC) is False

    cb.reset(ProviderName.ANTHROPIC)
    assert cb.get_stats(ProviderName.ANTHROPIC).state == CircuitState.CLOSED
    assert cb.allow_request(ProviderName.ANTHROPIC) is True

    cb.trip(ProviderName.GROQ)
    cb.trip(ProviderName.OPENAI)
    cb.reset_all()
    snap = cb.snapshot()
    assert snap[ProviderName.GROQ.value].state == CircuitState.CLOSED
    assert snap[ProviderName.OPENAI.value].state == CircuitState.CLOSED


def test_circuit_breaker_validates_params_and_ignores_non_finite_latency() -> None:
    with pytest.raises(ValueError, match="recovery_seconds"):
        CircuitBreakerRegistry(recovery_seconds=float("nan"))
    with pytest.raises(ValueError, match="recovery_seconds"):
        CircuitBreakerRegistry(recovery_seconds=-1.0)
    with pytest.raises(ValueError, match="ewma_alpha"):
        CircuitBreakerRegistry(ewma_alpha=0.0)
    with pytest.raises(ValueError, match="ewma_alpha"):
        CircuitBreakerRegistry(ewma_alpha=1.5)
    with pytest.raises(ValueError, match="ewma_alpha"):
        CircuitBreakerRegistry(ewma_alpha=float("inf"))

    cb = CircuitBreakerRegistry()
    cb.record_success(ProviderName.GROQ, latency_ms=100.0)
    cb.record_success(ProviderName.GROQ, latency_ms=float("nan"))
    cb.record_success(ProviderName.GROQ, latency_ms=float("inf"))
    assert cb.get_stats(ProviderName.GROQ).ewma_latency_ms == pytest.approx(100.0)


def test_smart_router_lowest_latency_and_lowest_cost_and_canary() -> None:
    registry = _make_registry()
    cb = CircuitBreakerRegistry()
    router = SmartRouter(rng=random.Random(42))

    # Seed EWMA latencies
    cb.record_success(ProviderName.GROQ, latency_ms=120.0)
    cb.record_success(ProviderName.OPENAI, latency_ms=35.0)
    cb.record_success(ProviderName.ANTHROPIC, latency_ms=80.0)

    fastest_order = router.order_candidates(
        strategy=RoutingStrategy.LOWEST_LATENCY,
        primary=ProviderName.GROQ,
        fallback_chain=[ProviderName.OPENAI, ProviderName.ANTHROPIC],
        circuit_registry=cb,
        provider_registry=registry,
    )
    assert fastest_order == [ProviderName.OPENAI, ProviderName.ANTHROPIC, ProviderName.GROQ]

    # LOWEST_COST: mock (0.015) < openai/gemini (0.375) < groq (0.69) < anthropic (9.0)
    cheapest_order = router.order_candidates(
        strategy=RoutingStrategy.LOWEST_COST,
        primary=ProviderName.ANTHROPIC,
        fallback_chain=[ProviderName.GROQ, ProviderName.OPENAI, ProviderName.MOCK],
        circuit_registry=cb,
        provider_registry=registry,
    )
    assert cheapest_order == [
        ProviderName.MOCK,
        ProviderName.OPENAI,
        ProviderName.GROQ,
        ProviderName.ANTHROPIC,
    ]

    # OPEN circuit provider is filtered out
    cb.trip(ProviderName.OPENAI)
    filtered_order = router.order_candidates(
        strategy=RoutingStrategy.LOWEST_LATENCY,
        primary=ProviderName.GROQ,
        fallback_chain=[ProviderName.OPENAI, ProviderName.ANTHROPIC],
        circuit_registry=cb,
        provider_registry=registry,
    )
    assert ProviderName.OPENAI not in filtered_order
    assert filtered_order == [ProviderName.ANTHROPIC, ProviderName.GROQ]

    # WEIGHTED_CANARY picks weighted provider deterministically when one weight dominates
    canary_order = router.order_candidates(
        strategy=RoutingStrategy.WEIGHTED_CANARY,
        primary=ProviderName.GROQ,
        fallback_chain=[ProviderName.ANTHROPIC, ProviderName.MOCK],
        circuit_registry=cb,
        provider_registry=registry,
        weights={"groq": 0.0, "anthropic": 0.0, "mock": 100.0},
    )
    assert canary_order[0] == ProviderName.MOCK
    assert set(canary_order) == {ProviderName.GROQ, ProviderName.ANTHROPIC, ProviderName.MOCK}

    # Non-finite or invalid canary weights fall back safely without crashing
    fallback_order = router.order_candidates(
        strategy=RoutingStrategy.WEIGHTED_CANARY,
        primary=ProviderName.GROQ,
        fallback_chain=[ProviderName.ANTHROPIC, ProviderName.MOCK],
        circuit_registry=cb,
        provider_registry=registry,
        weights={"groq": float("nan"), "anthropic": float("inf"), "mock": "bad"},  # type: ignore[dict-item]
    )
    assert fallback_order == [ProviderName.GROQ, ProviderName.ANTHROPIC, ProviderName.MOCK]


@pytest.mark.asyncio
async def test_failover_executor_complete_recovers_from_chaos_503() -> None:
    registry = _make_registry()
    cb = CircuitBreakerRegistry(failure_threshold=2, recovery_seconds=30.0)
    router = SmartRouter()
    executor = FailoverExecutor(registry, cb, router)

    # Inject forced 503 on primary (GROQ); secondary (OPENAI) stays healthy
    registry.update_chaos(ProviderName.GROQ, force_status=503)

    request = _make_request("Please contact [PII_EMAIL_1] regarding account [PII_SSN_1].")
    candidates = router.order_candidates(
        strategy=RoutingStrategy.PRIORITY,
        primary=ProviderName.GROQ,
        fallback_chain=[ProviderName.OPENAI, ProviderName.MOCK],
        circuit_registry=cb,
        provider_registry=registry,
    )

    completion, outcomes, spans = await executor.execute_complete(request, candidates)

    assert completion.provider == ProviderName.OPENAI
    assert "[PII_EMAIL_1]" in completion.content
    assert "[PII_SSN_1]" in completion.content
    assert len(outcomes) == 2
    assert outcomes[0].provider == ProviderName.GROQ
    assert outcomes[0].success is False
    assert outcomes[0].status_code == 503
    assert outcomes[1].provider == ProviderName.OPENAI
    assert outcomes[1].success is True
    assert outcomes[1].status_code == 200

    assert [s.name for s in spans] == ["provider_attempt_groq", "provider_attempt_openai"]
    assert spans[0].status == "error"
    assert spans[1].status == "ok"
    assert cb.get_stats(ProviderName.GROQ).failure_count == 1
    assert cb.get_stats(ProviderName.OPENAI).success_count == 1


@pytest.mark.asyncio
async def test_failover_executor_stream_recovers_from_chaos_503() -> None:
    registry = _make_registry()
    cb = CircuitBreakerRegistry(failure_threshold=3, recovery_seconds=30.0)
    router = SmartRouter()
    executor = FailoverExecutor(registry, cb, router)

    registry.update_chaos(ProviderName.GROQ, force_status=503)

    request = _make_request("Stream a response referencing [PII_EMAIL_1].", stream=True)
    provider, model, stream_iter, outcomes, spans = await executor.execute_stream(
        request,
        [ProviderName.GROQ, ProviderName.OPENAI, ProviderName.MOCK],
    )

    assert provider == ProviderName.OPENAI
    assert model == registry.default_model_for(ProviderName.OPENAI)
    assert len(outcomes) == 2
    assert outcomes[0].success is False
    assert outcomes[0].status_code == 503
    assert outcomes[1].success is True
    assert [s.name for s in spans] == ["provider_attempt_groq", "provider_attempt_openai"]

    chunks = [chunk async for chunk in stream_iter]
    assert len(chunks) >= 2
    assert chunks[-1].is_final is True
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].prompt_tokens > 0
    assert chunks[-1].completion_tokens > 0

    full_text = "".join(c.delta_text for c in chunks if not c.is_final)
    assert "[PII_EMAIL_1]" in full_text


@pytest.mark.asyncio
async def test_failover_executor_raises_when_all_providers_fail() -> None:
    registry = _make_registry()
    cb = CircuitBreakerRegistry()
    router = SmartRouter()
    executor = FailoverExecutor(registry, cb, router)

    registry.update_chaos(ProviderName.GROQ, force_status=429)
    registry.update_chaos(ProviderName.OPENAI, force_status=503)

    with pytest.raises(ProviderTransientError) as exc_info:
        await executor.execute_complete(
            _make_request(),
            [ProviderName.GROQ, ProviderName.OPENAI],
        )

    assert exc_info.value.status_code == 503
    registry.reset_all_chaos()
    assert registry.get_chaos(ProviderName.GROQ).force_status is None
    assert registry.get_chaos(ProviderName.OPENAI).force_status is None


@pytest.mark.asyncio
async def test_failover_executor_resolves_aegis_balanced_alias() -> None:
    registry = _make_registry()
    cb = CircuitBreakerRegistry()
    router = SmartRouter()
    executor = FailoverExecutor(registry, cb, router)

    completion, outcomes, _ = await executor.execute_complete(
        _make_request(model="aegis-balanced"),
        [ProviderName.GROQ],
    )
    expected_model = registry.default_model_for(ProviderName.GROQ)
    assert completion.model == expected_model
    assert outcomes[0].model == expected_model
