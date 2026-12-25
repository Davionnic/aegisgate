"""Failover execution engine for non-streaming and streaming LLM completions."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator

from aegisgate.domain.enums import ProviderName
from aegisgate.domain.types import (
    InternalChatRequest,
    ProviderAttemptOutcome,
    ProviderCompletion,
    ProviderStreamDelta,
    ProviderTransientError,
    SpanEvent,
)
from aegisgate.providers.registry import ProviderRegistry
from aegisgate.routing.circuit_breaker import CircuitBreakerRegistry
from aegisgate.routing.selector import SmartRouter

_AUTO_MODEL_ALIASES = frozenset({"", "auto", "aegis-auto", "aegis-balanced", "default"})


class FailoverExecutor:
    """Executes provider candidates with circuit-breaker updates, spans, and shadow traffic."""

    def __init__(
        self,
        provider_registry: ProviderRegistry,
        circuit_registry: CircuitBreakerRegistry,
        router: SmartRouter,
    ) -> None:
        self._provider_registry = provider_registry
        self._circuit_registry = circuit_registry
        self._router = router
        self._background_tasks: set[asyncio.Task[None]] = set()

    def _resolve_model(
        self,
        request_model: str,
        provider: ProviderName,
        attempt_index: int,
    ) -> str:
        normalized = request_model.strip().lower()
        if attempt_index > 0 or normalized in _AUTO_MODEL_ALIASES:
            return self._provider_registry.default_model_for(provider)
        return request_model

    async def _run_shadow(
        self,
        request: InternalChatRequest,
        shadow_provider: ProviderName,
    ) -> None:
        if not self._circuit_registry.allow_request(shadow_provider):
            return
        try:
            adapter = self._provider_registry.get_provider(shadow_provider)
            model = self._provider_registry.default_model_for(shadow_provider)
            completion = await adapter.complete(request, model=model)
            self._circuit_registry.record_success(shadow_provider, completion.total_latency_ms)
        except Exception:
            # Shadow traffic must never impact primary request latency or reliability.
            return

    def _schedule_shadow(
        self,
        request: InternalChatRequest,
        shadow_provider: ProviderName,
    ) -> None:
        task = asyncio.create_task(self._run_shadow(request, shadow_provider))
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def execute_complete(
        self,
        request: InternalChatRequest,
        candidates: list[ProviderName],
        shadow_provider: ProviderName | None = None,
    ) -> tuple[ProviderCompletion, list[ProviderAttemptOutcome], list[SpanEvent]]:
        """Execute candidates in order, failing over on ProviderTransientError."""
        if not candidates:
            raise ProviderTransientError(
                status_code=503,
                provider="gateway",
                message="No healthy upstream providers available",
            )

        exec_start = time.perf_counter()
        outcomes: list[ProviderAttemptOutcome] = []
        spans: list[SpanEvent] = []
        last_error: ProviderTransientError | None = None

        for idx, provider_name in enumerate(candidates):
            if not self._circuit_registry.allow_request(provider_name):
                continue

            adapter = self._provider_registry.get_provider(provider_name)
            resolved_model = self._resolve_model(request.model, provider_name, idx)
            attempt_start = time.perf_counter()
            start_offset_ms = (attempt_start - exec_start) * 1000.0

            try:
                completion = await adapter.complete(request, model=resolved_model)
            except ProviderTransientError as exc:
                duration_ms = round((time.perf_counter() - attempt_start) * 1000.0, 3)
                self._circuit_registry.record_failure(provider_name)
                outcomes.append(
                    ProviderAttemptOutcome(
                        provider=provider_name,
                        model=resolved_model,
                        success=False,
                        latency_ms=duration_ms,
                        status_code=exc.status_code,
                        error=exc.message,
                    )
                )
                spans.append(
                    SpanEvent(
                        name=f"provider_attempt_{provider_name.value}",
                        start_offset_ms=start_offset_ms,
                        duration_ms=duration_ms,
                        status="error",
                        attributes={
                            "provider": provider_name.value,
                            "model": resolved_model,
                            "status_code": exc.status_code,
                            "error": exc.message,
                        },
                    )
                )
                last_error = exc
                continue

            duration_ms = round((time.perf_counter() - attempt_start) * 1000.0, 3)
            self._circuit_registry.record_success(provider_name, completion.total_latency_ms)
            outcomes.append(
                ProviderAttemptOutcome(
                    provider=provider_name,
                    model=completion.model,
                    success=True,
                    latency_ms=duration_ms,
                    status_code=200,
                )
            )
            spans.append(
                SpanEvent(
                    name=f"provider_attempt_{provider_name.value}",
                    start_offset_ms=start_offset_ms,
                    duration_ms=duration_ms,
                    status="ok",
                    attributes={
                        "provider": provider_name.value,
                        "model": completion.model,
                        "status_code": 200,
                    },
                )
            )

            if shadow_provider is not None and shadow_provider != provider_name:
                self._schedule_shadow(request, shadow_provider)

            return completion, outcomes, spans

        if last_error is not None:
            raise last_error
        raise ProviderTransientError(
            status_code=503,
            provider="gateway",
            message="All upstream provider candidates were skipped or unavailable",
        )

    async def execute_stream(
        self,
        request: InternalChatRequest,
        candidates: list[ProviderName],
    ) -> tuple[
        ProviderName,
        str,
        AsyncIterator[ProviderStreamDelta],
        list[ProviderAttemptOutcome],
        list[SpanEvent],
    ]:
        """Open a stream on the first healthy provider yielding a first chunk without error."""
        if not candidates:
            raise ProviderTransientError(
                status_code=503,
                provider="gateway",
                message="No healthy upstream providers available for streaming",
            )

        exec_start = time.perf_counter()
        outcomes: list[ProviderAttemptOutcome] = []
        spans: list[SpanEvent] = []
        last_error: ProviderTransientError | None = None

        for idx, provider_name in enumerate(candidates):
            if not self._circuit_registry.allow_request(provider_name):
                continue

            adapter = self._provider_registry.get_provider(provider_name)
            resolved_model = self._resolve_model(request.model, provider_name, idx)
            attempt_start = time.perf_counter()
            start_offset_ms = (attempt_start - exec_start) * 1000.0

            raw_stream = adapter.stream(request, model=resolved_model)
            try:
                first_chunk = await anext(raw_stream)
            except ProviderTransientError as exc:
                duration_ms = round((time.perf_counter() - attempt_start) * 1000.0, 3)
                self._circuit_registry.record_failure(provider_name)
                outcomes.append(
                    ProviderAttemptOutcome(
                        provider=provider_name,
                        model=resolved_model,
                        success=False,
                        latency_ms=duration_ms,
                        status_code=exc.status_code,
                        error=exc.message,
                    )
                )
                spans.append(
                    SpanEvent(
                        name=f"provider_attempt_{provider_name.value}",
                        start_offset_ms=start_offset_ms,
                        duration_ms=duration_ms,
                        status="error",
                        attributes={
                            "provider": provider_name.value,
                            "model": resolved_model,
                            "status_code": exc.status_code,
                            "error": exc.message,
                        },
                    )
                )
                last_error = exc
                aclose = getattr(raw_stream, "aclose", None)
                if callable(aclose):
                    with contextlib.suppress(Exception):
                        await aclose()
                continue
            except StopAsyncIteration:
                duration_ms = round((time.perf_counter() - attempt_start) * 1000.0, 3)
                err = ProviderTransientError(
                    status_code=502,
                    provider=provider_name.value,
                    message=f"Provider '{provider_name.value}' returned an empty stream",
                )
                self._circuit_registry.record_failure(provider_name)
                outcomes.append(
                    ProviderAttemptOutcome(
                        provider=provider_name,
                        model=resolved_model,
                        success=False,
                        latency_ms=duration_ms,
                        status_code=502,
                        error=err.message,
                    )
                )
                spans.append(
                    SpanEvent(
                        name=f"provider_attempt_{provider_name.value}",
                        start_offset_ms=start_offset_ms,
                        duration_ms=duration_ms,
                        status="error",
                        attributes={
                            "provider": provider_name.value,
                            "model": resolved_model,
                            "status_code": 502,
                            "error": err.message,
                        },
                    )
                )
                last_error = err
                aclose = getattr(raw_stream, "aclose", None)
                if callable(aclose):
                    with contextlib.suppress(Exception):
                        await aclose()
                continue

            ttft_ms = round((time.perf_counter() - attempt_start) * 1000.0, 3)
            used_model = first_chunk.model or resolved_model
            self._circuit_registry.record_success(provider_name, ttft_ms)
            outcomes.append(
                ProviderAttemptOutcome(
                    provider=provider_name,
                    model=used_model,
                    success=True,
                    latency_ms=ttft_ms,
                    status_code=200,
                )
            )
            spans.append(
                SpanEvent(
                    name=f"provider_attempt_{provider_name.value}",
                    start_offset_ms=start_offset_ms,
                    duration_ms=ttft_ms,
                    status="ok",
                    attributes={
                        "provider": provider_name.value,
                        "model": used_model,
                        "status_code": 200,
                        "stream": True,
                    },
                )
            )

            async def _chain_stream(
                head: ProviderStreamDelta = first_chunk,
                tail: AsyncIterator[ProviderStreamDelta] = raw_stream,
            ) -> AsyncIterator[ProviderStreamDelta]:
                try:
                    yield head
                    async for item in tail:
                        yield item
                finally:
                    aclose = getattr(tail, "aclose", None)
                    if callable(aclose):
                        with contextlib.suppress(Exception):
                            await aclose()

            return provider_name, used_model, _chain_stream(), outcomes, spans

        if last_error is not None:
            raise last_error
        raise ProviderTransientError(
            status_code=503,
            provider="gateway",
            message="All upstream provider candidates failed to start stream",
        )
