"""Control-plane endpoints for routing policies, provider health, circuits, and chaos lab."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aegisgate.api.deps import get_db_session, get_gateway
from aegisgate.core.gateway import GatewayService
from aegisgate.db.models import ProviderEndpointConfig, RoutingPolicy
from aegisgate.schemas.management import (
    ChaosConfigUpdate,
    ProviderHealthRead,
    RoutingPolicyCreate,
    RoutingPolicyRead,
    RoutingPolicyUpdate,
)

router = APIRouter(prefix="/api/v1", tags=["policies-and-chaos"])


def _build_provider_health(
    row: ProviderEndpointConfig,
    gateway: GatewayService,
) -> ProviderHealthRead:
    stats = gateway.circuit_registry.get_stats(row.provider)
    chaos = gateway.provider_registry.get_chaos(row.provider)
    return ProviderHealthRead(
        provider=row.provider,
        display_name=row.display_name,
        default_model=row.default_model,
        enabled=row.enabled,
        live_key_configured=gateway.provider_registry.is_live(row.provider),
        weight=row.weight,
        circuit_state=stats.state.value,
        failure_count=stats.failure_count,
        success_count=stats.success_count,
        ewma_latency_ms=round(stats.ewma_latency_ms, 2),
        chaos_error_rate=chaos.error_rate,
        chaos_latency_ms=chaos.added_latency_ms,
        chaos_force_status=chaos.force_status,
    )


@router.get("/policies", response_model=list[RoutingPolicyRead])
async def list_policies(
    session: AsyncSession = Depends(get_db_session),
) -> list[RoutingPolicy]:
    """List all routing policies."""
    rows = (
        await session.execute(select(RoutingPolicy).order_by(RoutingPolicy.created_at.asc()))
    ).scalars().all()
    return list(rows)


@router.post("/policies", response_model=RoutingPolicyRead, status_code=201)
async def create_policy(
    payload: RoutingPolicyCreate,
    session: AsyncSession = Depends(get_db_session),
) -> RoutingPolicy:
    """Create a new routing & guardrail policy."""
    existing = (
        await session.execute(select(RoutingPolicy).where(RoutingPolicy.slug == payload.slug))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"Policy '{payload.slug}' already exists")
    policy = RoutingPolicy(**payload.model_dump())
    session.add(policy)
    await session.commit()
    await session.refresh(policy)
    return policy


NON_NULLABLE_POLICY_FIELDS = frozenset(
    {
        "name",
        "description",
        "strategy",
        "primary_provider",
        "fallback_chain",
        "canary_weights",
        "cache_enabled",
        "semantic_threshold",
        "pii_mode",
        "block_injections",
        "injection_threshold",
    }
)


@router.patch("/policies/{slug}", response_model=RoutingPolicyRead)
async def update_policy(
    slug: str,
    payload: RoutingPolicyUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> RoutingPolicy:
    """Update an existing routing policy."""
    policy = (
        await session.execute(select(RoutingPolicy).where(RoutingPolicy.slug == slug))
    ).scalar_one_or_none()
    if policy is None:
        raise HTTPException(status_code=404, detail=f"Policy '{slug}' not found")
    changes = payload.model_dump(exclude_unset=True)
    for field_name, value in changes.items():
        if value is None and field_name in NON_NULLABLE_POLICY_FIELDS:
            raise HTTPException(
                status_code=422,
                detail=f"Policy field '{field_name}' cannot be null",
            )
    for field_name, value in changes.items():
        setattr(policy, field_name, value)
    await session.commit()
    await session.refresh(policy)
    return policy


@router.get("/providers", response_model=list[ProviderHealthRead])
async def list_providers(
    session: AsyncSession = Depends(get_db_session),
    gateway: GatewayService = Depends(get_gateway),
) -> list[ProviderHealthRead]:
    """Return live provider health, circuit-breaker states, and chaos settings."""
    rows = (
        await session.execute(
            select(ProviderEndpointConfig).order_by(ProviderEndpointConfig.provider.asc())
        )
    ).scalars().all()
    return [_build_provider_health(row, gateway) for row in rows]


@router.patch("/providers/{provider}/chaos", response_model=ProviderHealthRead)
async def update_provider_chaos(
    provider: str,
    payload: ChaosConfigUpdate,
    session: AsyncSession = Depends(get_db_session),
    gateway: GatewayService = Depends(get_gateway),
) -> ProviderHealthRead:
    """Update live chaos fault injection parameters for a provider."""
    row = (
        await session.execute(
            select(ProviderEndpointConfig).where(ProviderEndpointConfig.provider == provider)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Provider '{provider}' not found")

    data = payload.model_dump(exclude_unset=True)
    for field_name in ("enabled", "weight", "chaos_error_rate", "chaos_latency_ms"):
        if field_name in data and data[field_name] is None:
            raise HTTPException(
                status_code=422,
                detail=f"Chaos field '{field_name}' cannot be null",
            )
    if "enabled" in data:
        row.enabled = data["enabled"]
    if "weight" in data:
        row.weight = data["weight"]
    if "chaos_error_rate" in data:
        row.chaos_error_rate = data["chaos_error_rate"]
    if "chaos_latency_ms" in data:
        row.chaos_latency_ms = data["chaos_latency_ms"]
    if "chaos_force_status" in data:
        row.chaos_force_status = data["chaos_force_status"]

    gateway.provider_registry.update_chaos(
        provider,
        error_rate=row.chaos_error_rate,
        added_latency_ms=row.chaos_latency_ms,
        force_status=row.chaos_force_status,
    )
    await session.commit()
    await session.refresh(row)
    return _build_provider_health(row, gateway)


@router.post("/providers/{provider}/circuit/trip", response_model=ProviderHealthRead)
async def trip_provider_circuit(
    provider: str,
    session: AsyncSession = Depends(get_db_session),
    gateway: GatewayService = Depends(get_gateway),
) -> ProviderHealthRead:
    """Manually trip a provider's circuit breaker to OPEN."""
    row = (
        await session.execute(
            select(ProviderEndpointConfig).where(ProviderEndpointConfig.provider == provider)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Provider '{provider}' not found")
    gateway.circuit_registry.trip(provider)
    return _build_provider_health(row, gateway)


@router.post("/providers/{provider}/circuit/reset", response_model=ProviderHealthRead)
async def reset_provider_circuit(
    provider: str,
    session: AsyncSession = Depends(get_db_session),
    gateway: GatewayService = Depends(get_gateway),
) -> ProviderHealthRead:
    """Manually reset a provider's circuit breaker to CLOSED."""
    row = (
        await session.execute(
            select(ProviderEndpointConfig).where(ProviderEndpointConfig.provider == provider)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Provider '{provider}' not found")
    gateway.circuit_registry.reset(provider)
    return _build_provider_health(row, gateway)
