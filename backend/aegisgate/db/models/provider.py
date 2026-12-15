"""ProviderEndpointConfig ORM model for upstream adapters and chaos simulation."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import Boolean, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from aegisgate.db.base import Base, TimestampMixin


def _uuid() -> str:
    return uuid4().hex


class ProviderEndpointConfig(TimestampMixin, Base):
    """Per-provider runtime routing weights and chaos fault injection parameters."""

    __tablename__ = "provider_configs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    default_model: Mapped[str] = mapped_column(String(120), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    weight: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    chaos_error_rate: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    chaos_latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chaos_force_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
