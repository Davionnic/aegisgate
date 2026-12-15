"""Tenant and SHA-256 hashed VirtualKey ORM models."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from aegisgate.db.base import Base, TimestampMixin


def _uuid() -> str:
    return uuid4().hex


class Tenant(TimestampMixin, Base):
    """Logical organization or workspace with budget and quota isolation."""

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    monthly_budget_usd: Mapped[float] = mapped_column(Float, default=50.0, nullable=False)
    spent_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    virtual_keys: Mapped[list[VirtualKey]] = relationship(
        back_populates="tenant",
        cascade="all, delete-orphan",
    )


class VirtualKey(TimestampMixin, Base):
    """SHA-256 hashed virtual gateway API key scoped to a tenant."""

    __tablename__ = "virtual_keys"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["chat"], nullable=False)
    rpm_limit: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    tpm_limit: Mapped[int] = mapped_column(Integer, default=60000, nullable=False)
    monthly_budget_usd: Mapped[float] = mapped_column(Float, default=25.0, nullable=False)
    spent_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    default_policy_slug: Mapped[str] = mapped_column(
        String(80),
        default="balanced-prod",
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tenant: Mapped[Tenant] = relationship(back_populates="virtual_keys")
