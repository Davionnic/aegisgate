"""Telemetry analytics, span waterfall, cache stats, and guardrail sandbox schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SpanRead(BaseModel):
    """Single execution span in a request waterfall."""

    name: str
    start_offset_ms: float
    duration_ms: float
    status: str
    attributes: dict[str, Any] = Field(default_factory=dict)


class TraceSummaryRead(BaseModel):
    """Compact request log entry for the Trace Explorer table."""

    model_config = ConfigDict(from_attributes=True)

    trace_id: str
    tenant_id: str
    policy_slug: str
    model_requested: str
    provider_used: str
    model_used: str
    status_code: int
    stream: bool
    cache_tier: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    saved_cost_usd: float
    ttft_ms: float
    total_latency_ms: float
    failover_count: int
    pii_redactions: int
    guardrail_action: str
    guardrail_reason: str | None
    prompt_preview: str
    created_at: datetime


class TraceDetailRead(TraceSummaryRead):
    """Full request trace including response preview and span waterfall."""

    response_preview: str
    spans_json: list[dict[str, Any]] = Field(default_factory=list)


class ProviderMatrixRow(BaseModel):
    """Per-provider aggregated volume, latency, error rate, and spend."""

    provider: str
    requests: int
    avg_latency_ms: float
    avg_ttft_ms: float
    error_rate: float
    total_cost_usd: float
    circuit_state: str


class TimeSeriesBucket(BaseModel):
    """Bucketed telemetry point for Command Center SVG charts."""

    label: str
    requests: int
    cache_hits: int
    avg_latency_ms: float
    blocked: int


class OverviewMetricsRead(BaseModel):
    """Top-level gateway KPIs and breakdown charts."""

    total_requests: int
    cache_hit_rate: float
    l1_hits: int
    l2_semantic_hits: int
    avg_latency_ms: float
    p95_latency_ms: float
    avg_ttft_ms: float
    failover_recoveries: int
    guardrail_blocks: int
    pii_tokens_redacted: int
    total_cost_usd: float
    total_saved_usd: float
    provider_matrix: list[ProviderMatrixRow]
    series: list[TimeSeriesBucket]


class CacheStatsRead(BaseModel):
    """Live L1 exact + L2 semantic cache statistics."""

    l1_entries: int
    l1_hits: int
    l1_misses: int
    l2_entries: int
    l2_hits: int
    l2_misses: int
    combined_hit_rate: float


class GuardrailInspectRequest(BaseModel):
    """Input payload for the interactive Firewall & PII Vault sandbox."""

    text: str = Field(min_length=1)
    pii_mode: str = "vault_rehydrate"
    block_injections: bool = True
    injection_threshold: float = Field(default=0.65, ge=0.1, le=1.0)

    @field_validator("text")
    @classmethod
    def _reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value

    @field_validator("pii_mode")
    @classmethod
    def _check_pii_mode(cls, value: str) -> str:
        from aegisgate.domain.enums import PIIMode

        normalized = value.strip().lower()
        allowed = {mode.value for mode in PIIMode}
        if normalized not in allowed:
            raise ValueError(
                f"Unknown PII mode '{value}'. Supported: {', '.join(sorted(allowed))}"
            )
        return normalized


class GuardrailFindingRead(BaseModel):
    """Single detected threat or PII item."""

    category: str
    rule: str
    severity: float
    snippet: str = ""


class GuardrailInspectResponse(BaseModel):
    """Detailed firewall analysis plus outbound vaulted text and rehydration preview."""

    action: str
    risk_score: float
    reason: str | None
    vaulted_text: str
    rehydrated_preview: str
    pii_map: dict[str, str]
    findings: list[GuardrailFindingRead]


class DemoCredentialsRead(BaseModel):
    """Pre-seeded demo virtual key and policies for zero-friction playground onboarding."""

    demo_api_key: str
    demo_tenant_slug: str
    default_policy_slug: str
    policies: list[str]
