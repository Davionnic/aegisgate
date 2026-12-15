"""RoutingPolicy ORM model controlling failover, caching, and guardrails."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import JSON, Boolean, Float, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from aegisgate.db.base import Base, TimestampMixin


def _uuid() -> str:
    return uuid4().hex


class RoutingPolicy(TimestampMixin, Base):
    """Declarative routing, caching, and security policy applied to gateway traffic."""

    __tablename__ = "routing_policies"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    strategy: Mapped[str] = mapped_column(String(32), default="priority", nullable=False)
    primary_provider: Mapped[str] = mapped_column(String(32), default="groq", nullable=False)
    fallback_chain: Mapped[list[str]] = mapped_column(
        JSON,
        default=lambda: ["groq", "openai", "anthropic", "mock"],
        nullable=False,
    )
    canary_weights: Mapped[dict[str, float]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    shadow_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cache_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    semantic_threshold: Mapped[float] = mapped_column(Float, default=0.88, nullable=False)
    pii_mode: Mapped[str] = mapped_column(String(32), default="vault_rehydrate", nullable=False)
    block_injections: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    injection_threshold: Mapped[float] = mapped_column(Float, default=0.65, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
