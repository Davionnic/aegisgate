"""Control-plane management schemas for tenants, virtual keys, policies, and chaos."""

from __future__ import annotations

import math
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from aegisgate.domain.enums import KeyScope, PIIMode, ProviderName, RoutingStrategy


def _normalize_choice(value: str | None, allowed: type[StrEnum], label: str) -> str | None:
    """Lower-case and validate an enum-backed policy field."""
    if value is None:
        return None
    normalized = value.strip().lower()
    choices = {member.value for member in allowed}
    if normalized not in choices:
        raise ValueError(f"Unknown {label} '{value}'. Supported: {', '.join(sorted(choices))}")
    return normalized


def _normalize_providers(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    return [_normalize_choice(v, ProviderName, "provider") or "" for v in values]


def _normalize_canary_weights(values: dict[str, float] | None) -> dict[str, float] | None:
    if values is None:
        return None
    normalized: dict[str, float] = {}
    for raw_provider, weight in values.items():
        provider = _normalize_choice(raw_provider, ProviderName, "provider") or ""
        if not math.isfinite(weight) or weight < 0.0:
            raise ValueError(
                f"canary_weights['{raw_provider}'] must be a finite non-negative number"
            )
        normalized[provider] = weight
    return normalized


def _strip_required_name(value: str, label: str) -> str:
    # min_length counts spaces, so "   " would otherwise be accepted.
    stripped = value.strip()
    if len(stripped) < 2:
        raise ValueError(f"{label} must contain at least 2 non-whitespace characters")
    return stripped


class TenantCreate(BaseModel):
    """Create a new isolated tenant workspace."""

    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9-]+$")
    monthly_budget_usd: float = Field(default=50.0, gt=0.0, allow_inf_nan=False)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _strip_required_name(value, "tenant name")


class TenantRead(BaseModel):
    """Serialized tenant summary."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    slug: str
    monthly_budget_usd: float
    spent_usd: float
    is_active: bool
    created_at: datetime


class VirtualKeyCreate(BaseModel):
    """Issue a new virtual API key scoped to a tenant."""

    tenant_id: str
    name: str = Field(min_length=2, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["chat", "telemetry:read"])
    rpm_limit: int = Field(default=60, ge=1, le=100000)
    tpm_limit: int = Field(default=60000, ge=100, le=10000000)
    monthly_budget_usd: float = Field(default=25.0, gt=0.0, allow_inf_nan=False)
    default_policy_slug: str = Field(default="balanced-prod")

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _strip_required_name(value, "virtual key name")

    @field_validator("scopes")
    @classmethod
    def _check_scopes(cls, value: list[str]) -> list[str]:
        # Unknown scopes are never granted by has_scope(), so a typo such as
        # "chatt" would silently mint a key that cannot call the gateway.
        allowed = {scope.value for scope in KeyScope} | {"*"}
        normalized: list[str] = []
        for scope in value:
            item = scope.strip().lower()
            if item not in allowed:
                raise ValueError(
                    f"Unknown key scope '{scope}'. Supported: {', '.join(sorted(allowed))}"
                )
            if item not in normalized:
                normalized.append(item)
        if not normalized:
            raise ValueError("At least one key scope is required")
        return normalized


class VirtualKeyRead(BaseModel):
    """Serialized virtual key metadata (raw secret is returned only when minted or rotated)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    name: str
    key_prefix: str
    scopes: list[str]
    rpm_limit: int
    tpm_limit: int
    monthly_budget_usd: float
    spent_usd: float
    default_policy_slug: str
    is_active: bool
    last_used_at: datetime | None
    created_at: datetime


class VirtualKeyCreatedResponse(VirtualKeyRead):
    """One-time response exposing a freshly minted or rotated raw virtual key."""

    raw_key: str


class RoutingPolicyCreate(BaseModel):
    """Create a new gateway routing and guardrail policy."""

    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=2, max_length=120)
    description: str = ""
    strategy: str = "priority"
    primary_provider: str = "groq"
    fallback_chain: list[str] = Field(
        default_factory=lambda: ["groq", "openai", "anthropic", "mock"]
    )
    canary_weights: dict[str, float] = Field(default_factory=dict)
    shadow_provider: str | None = None
    cache_enabled: bool = True
    semantic_threshold: float = Field(default=0.88, ge=0.5, le=0.999)
    pii_mode: str = "vault_rehydrate"
    block_injections: bool = True
    injection_threshold: float = Field(default=0.65, ge=0.1, le=1.0)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _strip_required_name(value, "policy name")

    @field_validator("strategy")
    @classmethod
    def _check_strategy(cls, value: str) -> str:
        return _normalize_choice(value, RoutingStrategy, "routing strategy") or value

    @field_validator("pii_mode")
    @classmethod
    def _check_pii_mode(cls, value: str) -> str:
        return _normalize_choice(value, PIIMode, "PII mode") or value

    @field_validator("primary_provider", "shadow_provider")
    @classmethod
    def _check_provider(cls, value: str | None) -> str | None:
        return _normalize_choice(value, ProviderName, "provider")

    @field_validator("fallback_chain")
    @classmethod
    def _check_fallback_chain(cls, value: list[str]) -> list[str]:
        return _normalize_providers(value) or []

    @field_validator("canary_weights")
    @classmethod
    def _check_canary_weights(cls, value: dict[str, float]) -> dict[str, float]:
        return _normalize_canary_weights(value) or {}


class RoutingPolicyUpdate(BaseModel):
    """Partial update to an existing routing policy."""

    name: str | None = None
    description: str | None = None
    strategy: str | None = None
    primary_provider: str | None = None
    fallback_chain: list[str] | None = None
    canary_weights: dict[str, float] | None = None
    shadow_provider: str | None = None
    cache_enabled: bool | None = None
    semantic_threshold: float | None = Field(default=None, ge=0.5, le=0.999)
    pii_mode: str | None = None
    block_injections: bool | None = None
    injection_threshold: float | None = Field(default=None, ge=0.1, le=1.0)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_required_name(value, "policy name")

    @field_validator("strategy")
    @classmethod
    def _check_strategy(cls, value: str | None) -> str | None:
        return _normalize_choice(value, RoutingStrategy, "routing strategy")

    @field_validator("pii_mode")
    @classmethod
    def _check_pii_mode(cls, value: str | None) -> str | None:
        return _normalize_choice(value, PIIMode, "PII mode")

    @field_validator("primary_provider", "shadow_provider")
    @classmethod
    def _check_provider(cls, value: str | None) -> str | None:
        return _normalize_choice(value, ProviderName, "provider")

    @field_validator("fallback_chain")
    @classmethod
    def _check_fallback_chain(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_providers(value)

    @field_validator("canary_weights")
    @classmethod
    def _check_canary_weights(cls, value: dict[str, float] | None) -> dict[str, float] | None:
        return _normalize_canary_weights(value)


class RoutingPolicyRead(BaseModel):
    """Serialized routing policy."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    name: str
    description: str
    strategy: str
    primary_provider: str
    fallback_chain: list[str]
    canary_weights: dict[str, float]
    shadow_provider: str | None
    cache_enabled: bool
    semantic_threshold: float
    pii_mode: str
    block_injections: bool
    injection_threshold: float
    is_default: bool
    created_at: datetime

class ChaosConfigUpdate(BaseModel):
    """Runtime chaos fault injection parameters for a provider."""

    enabled: bool | None = None
    weight: float | None = Field(default=None, ge=0.0, le=100.0)
    chaos_error_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    chaos_latency_ms: int | None = Field(default=None, ge=0, le=10000)
    chaos_force_status: int | None = None

    @field_validator("chaos_force_status")
    @classmethod
    def _check_force_status(cls, value: int | None) -> int | None:
        # The forced status is raised as an upstream error; only error codes make sense.
        if value is not None and not 400 <= value <= 599:
            raise ValueError("chaos_force_status must be an HTTP error status between 400 and 599")
        return value


class ProviderHealthRead(BaseModel):
    """Live provider status merging DB config and in-memory circuit-breaker metrics."""

    provider: str
    display_name: str
    default_model: str
    enabled: bool
    live_key_configured: bool
    weight: float
    circuit_state: str
    failure_count: int
    success_count: int
    ewma_latency_ms: float
    chaos_error_rate: float
    chaos_latency_ms: int
    chaos_force_status: int | None = None


class WebhookCreate(BaseModel):
    """Register an HMAC-signed alert webhook."""

    tenant_id: str
    url: str = Field(min_length=8, max_length=500)
    secret: str = Field(min_length=8, max_length=128)
    events: list[str] = Field(
        default_factory=lambda: ["budget.threshold", "circuit.opened", "guardrail.blocked"]
    )

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        # Delivery uses httpx, which cannot send to non-http(s) or relative targets.
        candidate = value.strip()
        parsed = urlsplit(candidate)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Webhook url must be an absolute http:// or https:// URL")
        return candidate

    @field_validator("events")
    @classmethod
    def _check_events(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for event in value:
            item = event.strip().lower()
            if not item:
                raise ValueError("Webhook event names must not be blank")
            if item not in normalized:
                normalized.append(item)
        if not normalized:
            raise ValueError("At least one webhook event is required")
        return normalized


class WebhookRead(BaseModel):
    """Serialized webhook registration (secret masked)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    url: str
    events: list[str]
    is_active: bool
    created_at: datetime
