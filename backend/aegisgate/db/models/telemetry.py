"""RequestLog trace telemetry and HMAC WebhookEndpoint ORM models."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import JSON, Boolean, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from aegisgate.db.base import Base, TimestampMixin


def _uuid() -> str:
    return uuid4().hex


class RequestLog(TimestampMixin, Base):
    """Persisted gateway request trace including span waterfall and FinOps metrics."""

    __tablename__ = "request_logs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    trace_id: Mapped[str] = mapped_column(String(48), unique=True, index=True, nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    key_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    policy_slug: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    model_requested: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_used: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    model_used: Mapped[str] = mapped_column(String(120), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, default=200, index=True, nullable=False)
    stream: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cache_tier: Mapped[str] = mapped_column(String(24), default="miss", index=True, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    saved_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ttft_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    failover_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pii_redactions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    guardrail_action: Mapped[str] = mapped_column(
        String(24),
        default="allow",
        index=True,
        nullable=False,
    )
    guardrail_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_preview: Mapped[str] = mapped_column(Text, default="", nullable=False)
    response_preview: Mapped[str] = mapped_column(Text, default="", nullable=False)
    spans_json: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list, nullable=False)


class WebhookEndpoint(TimestampMixin, Base):
    """Registered webhook target for signed FinOps and security alerts."""

    __tablename__ = "webhook_endpoints"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    secret: Mapped[str] = mapped_column(String(128), nullable=False)
    events: Mapped[list[str]] = mapped_column(
        JSON,
        default=lambda: ["budget.threshold", "circuit.opened", "guardrail.blocked"],
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
