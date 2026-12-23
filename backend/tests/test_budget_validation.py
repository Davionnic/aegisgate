"""Validation tests for tenant and virtual-key monthly budgets."""

from __future__ import annotations

import math

import httpx
import pytest
from pydantic import ValidationError

from aegisgate.schemas.management import TenantCreate, VirtualKeyCreate


@pytest.mark.parametrize("bad_budget", [0.0, -10.0, math.nan, math.inf, -math.inf])
def test_monthly_budget_rejects_non_positive_or_non_finite(bad_budget: float) -> None:
    with pytest.raises(ValidationError):
        TenantCreate(name="Acme Corp", slug="acme-corp", monthly_budget_usd=bad_budget)
    with pytest.raises(ValidationError):
        VirtualKeyCreate(tenant_id="t_123", name="Prod Key", monthly_budget_usd=bad_budget)


@pytest.mark.asyncio
async def test_create_tenant_rejects_infinity_budget_json(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.post(
        "/api/v1/tenants",
        content='{"name":"Acme Inf","slug":"acme-inf","monthly_budget_usd":Infinity}',
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422
    tenants = (await async_client.get("/api/v1/tenants")).json()
    assert all(t["slug"] != "acme-inf" for t in tenants)
