"""Control-plane CRUD endpoints for tenants, virtual API keys, and webhooks."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aegisgate.api.deps import get_db_session
from aegisgate.db.models import RoutingPolicy, Tenant, VirtualKey, WebhookEndpoint
from aegisgate.finops.auth import generate_virtual_key
from aegisgate.schemas.management import (
    TenantCreate,
    TenantRead,
    VirtualKeyCreate,
    VirtualKeyCreatedResponse,
    VirtualKeyRead,
    WebhookCreate,
    WebhookRead,
)

router = APIRouter(prefix="/api/v1", tags=["tenants-and-keys"])


@router.get("/tenants", response_model=list[TenantRead])
async def list_tenants(session: AsyncSession = Depends(get_db_session)) -> list[Tenant]:
    """List all tenant workspaces."""
    rows = (await session.execute(select(Tenant).order_by(Tenant.created_at.asc()))).scalars().all()
    return list(rows)


@router.post("/tenants", response_model=TenantRead, status_code=201)
async def create_tenant(
    payload: TenantCreate,
    session: AsyncSession = Depends(get_db_session),
) -> Tenant:
    """Create a new tenant workspace."""
    existing = (
        await session.execute(select(Tenant).where(Tenant.slug == payload.slug))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"Tenant slug '{payload.slug}' already exists")
    tenant = Tenant(
        name=payload.name,
        slug=payload.slug,
        monthly_budget_usd=payload.monthly_budget_usd,
    )
    session.add(tenant)
    await session.commit()
    await session.refresh(tenant)
    return tenant


@router.get("/keys", response_model=list[VirtualKeyRead])
async def list_virtual_keys(
    tenant_id: str | None = None,
    session: AsyncSession = Depends(get_db_session),
) -> list[VirtualKey]:
    """List virtual API keys with optional tenant filter."""
    stmt = select(VirtualKey).order_by(VirtualKey.created_at.desc())
    if tenant_id:
        stmt = stmt.where(VirtualKey.tenant_id == tenant_id)
    return list((await session.execute(stmt)).scalars().all())


@router.post("/keys", response_model=VirtualKeyCreatedResponse, status_code=201)
async def create_virtual_key(
    payload: VirtualKeyCreate,
    session: AsyncSession = Depends(get_db_session),
) -> VirtualKeyCreatedResponse:
    """Mint a new SHA-256 hashed virtual API key and return the raw secret once."""
    tenant = await session.get(Tenant, payload.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    policy = (
        await session.execute(
            select(RoutingPolicy).where(RoutingPolicy.slug == payload.default_policy_slug)
        )
    ).scalar_one_or_none()
    if policy is None:
        raise HTTPException(
            status_code=404,
            detail=f"Default policy '{payload.default_policy_slug}' not found",
        )

    raw_key, key_prefix, key_hash = generate_virtual_key("live")
    vkey = VirtualKey(
        tenant_id=payload.tenant_id,
        name=payload.name,
        key_prefix=key_prefix,
        key_hash=key_hash,
        scopes=payload.scopes,
        rpm_limit=payload.rpm_limit,
        tpm_limit=payload.tpm_limit,
        monthly_budget_usd=payload.monthly_budget_usd,
        default_policy_slug=payload.default_policy_slug,
        is_active=True,
    )
    session.add(vkey)
    await session.commit()
    await session.refresh(vkey)
    base = VirtualKeyRead.model_validate(vkey)
    return VirtualKeyCreatedResponse(**base.model_dump(), raw_key=raw_key)


@router.post("/keys/{key_id}/toggle", response_model=VirtualKeyRead)
async def toggle_virtual_key(
    key_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> VirtualKey:
    """Enable or revoke a virtual API key."""
    vkey = await session.get(VirtualKey, key_id)
    if vkey is None:
        raise HTTPException(status_code=404, detail="Virtual key not found")
    vkey.is_active = not vkey.is_active
    await session.commit()
    await session.refresh(vkey)
    return vkey


@router.get("/webhooks", response_model=list[WebhookRead])
async def list_webhooks(session: AsyncSession = Depends(get_db_session)) -> list[WebhookEndpoint]:
    """List registered HMAC alert webhooks."""
    rows = (
        await session.execute(select(WebhookEndpoint).order_by(WebhookEndpoint.created_at.desc()))
    ).scalars().all()
    return list(rows)


@router.post("/webhooks", response_model=WebhookRead, status_code=201)
async def create_webhook(
    payload: WebhookCreate,
    session: AsyncSession = Depends(get_db_session),
) -> WebhookEndpoint:
    """Register a new HMAC-signed webhook endpoint for a tenant."""
    tenant = await session.get(Tenant, payload.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    hook = WebhookEndpoint(
        tenant_id=payload.tenant_id,
        url=payload.url,
        secret=payload.secret,
        events=payload.events,
    )
    session.add(hook)
    await session.commit()
    await session.refresh(hook)
    return hook
