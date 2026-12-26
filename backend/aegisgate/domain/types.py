"""Internal domain dataclasses and error types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from aegisgate.domain.enums import CacheHitTier, GuardrailAction, ProviderName


class ProviderTransientError(Exception):
    """Retryable upstream error (HTTP 429, 5xx, timeout, or injected chaos fault)."""

    def __init__(self, status_code: int, provider: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.provider = provider
        self.message = message


class ProviderClientError(Exception):
    """Non-retryable upstream 4xx client error (400, 401, 403, 404, etc.)."""

    def __init__(self, status_code: int, provider: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.provider = provider
        self.message = message


@dataclass(slots=True)
class ChatTurn:
    """Single message turn inside a chat completion conversation."""

    role: str
    content: str


@dataclass(slots=True)
class InternalChatRequest:
    """Normalized gateway request passed through cache, guardrails, and routing."""

    trace_id: str
    tenant_id: str
    key_id: str
    policy_slug: str
    model: str
    messages: list[ChatTurn]
    temperature: float = 0.2
    max_tokens: int = 512
    stream: bool = False
    cache_bypass: bool = False
    response_schema: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ProviderCompletion:
    """Normalized non-streaming completion returned by an upstream provider."""

    provider: ProviderName
    model: str
    content: str
    prompt_tokens: int
    completion_tokens: int
    ttft_ms: float
    total_latency_ms: float
    finish_reason: str = "stop"
    cost_usd: float = 0.0


@dataclass(slots=True)
class ProviderStreamDelta:
    """Single incremental token chunk emitted by an async provider stream."""

    provider: ProviderName
    model: str
    delta_text: str
    is_final: bool = False
    finish_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass(slots=True)
class SpanEvent:
    """Microsecond-resolution span for OpenTelemetry-style trace waterfalls."""

    name: str
    start_offset_ms: float
    duration_ms: float
    status: str = "ok"
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize span for JSON storage and API responses."""
        return {
            "name": self.name,
            "start_offset_ms": round(self.start_offset_ms, 3),
            "duration_ms": round(self.duration_ms, 3),
            "status": self.status,
            "attributes": self.attributes,
        }


@dataclass(slots=True)
class GuardrailFinding:
    """Single detection emitted by PII or prompt-injection scanners."""

    category: str
    rule: str
    severity: float
    snippet: str = ""


@dataclass(slots=True)
class GuardrailDecision:
    """Aggregated verdict from the guardrail firewall."""

    action: GuardrailAction
    risk_score: float = 0.0
    reason: str | None = None
    findings: list[GuardrailFinding] = field(default_factory=list)
    vault_map: dict[str, str] = field(default_factory=dict)
    sanitized_messages: list[ChatTurn] = field(default_factory=list)


@dataclass(slots=True)
class ProviderAttemptOutcome:
    """Telemetry record of one upstream provider attempt during failover."""

    provider: ProviderName
    model: str
    success: bool
    latency_ms: float
    status_code: int = 200
    error: str | None = None


@dataclass(slots=True)
class RateLimitResult:
    """Outcome of sliding-window RPM/TPM rate-limit evaluation."""

    allowed: bool
    remaining_requests: int
    remaining_tokens: int
    retry_after_seconds: float = 0.0
    reason: str | None = None


@dataclass(slots=True)
class GatewayExecutionResult:
    """Full result of executing a non-streaming gateway chat completion."""

    trace_id: str
    completion_id: str
    created: int
    provider: ProviderName
    model: str
    content: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    ttft_ms: float
    total_latency_ms: float
    cache_tier: CacheHitTier
    failover_count: int
    pii_redactions: int
    guardrail_action: GuardrailAction
    guardrail_reason: str | None
    spans: list[SpanEvent] = field(default_factory=list)
