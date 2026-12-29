"""Deterministic chaos-configurable local provider for zero-key operation and fault testing."""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from aegisgate.domain.enums import ProviderName
from aegisgate.domain.types import (
    InternalChatRequest,
    ProviderCompletion,
    ProviderStreamDelta,
    ProviderTransientError,
)
from aegisgate.providers.base import BaseLLMProvider
from aegisgate.providers.pricing import (
    DEFAULT_MODEL_FOR_PROVIDER,
    calculate_cost_usd,
    estimate_messages_tokens,
    estimate_tokens,
)

_PII_PLACEHOLDER_RE = re.compile(r"\[PII_[A-Z0-9_]+\]")
_MAX_SLEEP_MS = 10_000.0


@dataclass(slots=True)
class ChaosState:
    """Mutable runtime fault-injection parameters for a provider."""

    error_rate: float = 0.0
    added_latency_ms: int = 0
    force_status: int | None = None


class MockChaosProvider(BaseLLMProvider):
    """Local provider impersonating any ProviderName with configurable chaos injection."""

    def __init__(
        self,
        provider_name: ProviderName = ProviderName.MOCK,
        default_model: str | None = None,
        chaos_state: ChaosState | None = None,
        base_latency_ms: float = 6.0,
        rng: random.Random | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.default_model = default_model or DEFAULT_MODEL_FOR_PROVIDER[provider_name]
        self.is_live = False
        self.chaos_state = chaos_state if chaos_state is not None else ChaosState()
        self._base_latency_ms = max(0.0, base_latency_ms)
        self._rng = rng if rng is not None else random.Random()

    def _maybe_inject_chaos(self) -> None:
        if self.chaos_state.force_status is not None:
            status = self.chaos_state.force_status
            raise ProviderTransientError(
                status_code=status,
                provider=self.provider_name.value,
                message=(
                    f"Chaos fault: forced HTTP {status} on provider '{self.provider_name.value}'"
                ),
            )
        if self.chaos_state.error_rate > 0.0 and self._rng.random() < self.chaos_state.error_rate:
            raise ProviderTransientError(
                status_code=503,
                provider=self.provider_name.value,
                message=(
                    f"Chaos fault: probabilistic error (rate={self.chaos_state.error_rate:.2f}) "
                    f"on provider '{self.provider_name.value}'"
                ),
            )

    async def _sleep_latency(self, extra_ms: float = 0.0) -> None:
        total_ms = min(_MAX_SLEEP_MS, max(0.0, self.chaos_state.added_latency_ms + extra_ms))
        if total_ms > 0.0:
            await asyncio.sleep(total_ms / 1000.0)

    def _extract_placeholders(self, request: InternalChatRequest) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for turn in request.messages:
            for match in _PII_PLACEHOLDER_RE.findall(turn.content):
                if match not in seen:
                    seen.add(match)
                    ordered.append(match)
        return ordered

    def _extract_last_user_prompt(self, request: InternalChatRequest) -> str:
        for turn in reversed(request.messages):
            if turn.role == "user" and turn.content.strip():
                return turn.content.strip()
        if request.messages:
            return request.messages[-1].content.strip()
        return ""

    def _build_schema_response(
        self,
        schema: dict[str, Any],
        prompt: str,
        placeholders: list[str],
    ) -> str:
        properties = schema.get("properties", {})
        payload: dict[str, Any] = {}
        if isinstance(properties, dict):
            for key, prop in properties.items():
                prop_type = prop.get("type", "string") if isinstance(prop, dict) else "string"
                if prop_type == "integer":
                    payload[key] = 1
                elif prop_type == "number":
                    payload[key] = 0.95
                elif prop_type == "boolean":
                    payload[key] = True
                elif prop_type == "array":
                    payload[key] = placeholders if placeholders else [self.provider_name.value]
                elif prop_type == "object":
                    payload[key] = {"provider": self.provider_name.value}
                else:
                    suffix = f" ({', '.join(placeholders)})" if placeholders else ""
                    payload[key] = f"AegisGate [{self.provider_name.value}] response{suffix}"
        if not payload:
            payload = {
                "provider": self.provider_name.value,
                "summary": prompt[:80],
                "entities": placeholders,
            }
        return json.dumps(payload, ensure_ascii=False)

    def _build_response(self, request: InternalChatRequest, resolved_model: str) -> str:
        prompt = self._extract_last_user_prompt(request)
        placeholders = self._extract_placeholders(request)

        if request.response_schema is not None and not (
            len(request.response_schema) == 1 and request.response_schema.get("type") == "text"
        ):
            return self._build_schema_response(request.response_schema, prompt, placeholders)

        lowered = prompt.lower()
        if any(word in lowered for word in ("hello", "hi ", "hey", "greet")):
            body = (
                f"Hello from AegisGate ({self.provider_name.value}/{resolved_model}). "
                "Your request passed through the guardrail firewall and smart router."
            )
        elif any(word in lowered for word in ("code", "python", "function", "sql", "bug")):
            body = (
                f"[{self.provider_name.value}/{resolved_model}] Engineering analysis: "
                "use structured typing, explicit error boundaries, and deterministic retries "
                "for resilient production services."
            )
        elif any(word in lowered for word in ("cost", "budget", "latency", "cache", "route")):
            body = (
                f"[{self.provider_name.value}/{resolved_model}] Gateway telemetry insight: "
                "semantic caching and EWMA latency routing minimize tail latency while "
                "protecting tenant FinOps budgets."
            )
        else:
            excerpt = prompt[:96].replace("\n", " ").strip()
            body = (
                f"[{self.provider_name.value}/{resolved_model}] Processed request: "
                f'"{excerpt}". All safety checks passed and response was synthesized cleanly.'
            )

        if placeholders:
            joined = ", ".join(placeholders)
            body = f"{body} Vaulted references confirmed: {joined}."

        return body

    async def complete(
        self,
        request: InternalChatRequest,
        model: str | None = None,
    ) -> ProviderCompletion:
        resolved_model = model or self.default_model
        start = time.perf_counter()

        await self._sleep_latency(self._base_latency_ms)
        self._maybe_inject_chaos()

        content = self._build_response(request, resolved_model)
        prompt_tokens = estimate_messages_tokens(request.messages)
        completion_tokens = estimate_tokens(content)
        total_latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
        ttft_ms = round(total_latency_ms * 0.35, 3)
        cost_usd = calculate_cost_usd(resolved_model, prompt_tokens, completion_tokens)

        return ProviderCompletion(
            provider=self.provider_name,
            model=resolved_model,
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            ttft_ms=ttft_ms,
            total_latency_ms=total_latency_ms,
            finish_reason="stop",
            cost_usd=cost_usd,
        )

    async def stream(
        self,
        request: InternalChatRequest,
        model: str | None = None,
    ) -> AsyncIterator[ProviderStreamDelta]:
        resolved_model = model or self.default_model

        # Apply TTFT latency and chaos check before emitting the first chunk
        # so FailoverExecutor can transparently fail over to a healthy provider.
        await self._sleep_latency(self._base_latency_ms * 0.5)
        self._maybe_inject_chaos()

        content = self._build_response(request, resolved_model)
        prompt_tokens = estimate_messages_tokens(request.messages)
        completion_tokens = estimate_tokens(content)

        words = content.split(" ")
        for idx, word in enumerate(words):
            token = word if idx == 0 else f" {word}"
            yield ProviderStreamDelta(
                provider=self.provider_name,
                model=resolved_model,
                delta_text=token,
                is_final=False,
            )
            await asyncio.sleep(0.002)

        yield ProviderStreamDelta(
            provider=self.provider_name,
            model=resolved_model,
            delta_text="",
            is_final=True,
            finish_reason="stop",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
