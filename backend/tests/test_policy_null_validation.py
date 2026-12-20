"""Regression tests for PATCH /api/v1/policies/{slug} null handling."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field",
    ["name", "strategy", "primary_provider", "fallback_chain", "cache_enabled", "pii_mode"],
)
async def test_patch_policy_rejects_null_for_non_nullable_field(
    async_client: AsyncClient, field: str
) -> None:
    policies = (await async_client.get("/api/v1/policies")).json()
    slug = policies[0]["slug"]
    response = await async_client.patch(f"/api/v1/policies/{slug}", json={field: None})
    assert response.status_code == 422
    assert field in response.json()["detail"]


@pytest.mark.asyncio
async def test_patch_policy_still_allows_clearing_shadow_provider(
    async_client: AsyncClient,
) -> None:
    policies = (await async_client.get("/api/v1/policies")).json()
    slug = policies[0]["slug"]
    set_resp = await async_client.patch(
        f"/api/v1/policies/{slug}", json={"shadow_provider": "mock"}
    )
    assert set_resp.status_code == 200
    assert set_resp.json()["shadow_provider"] == "mock"
    clear_resp = await async_client.patch(
        f"/api/v1/policies/{slug}", json={"shadow_provider": None}
    )
    assert clear_resp.status_code == 200
    assert clear_resp.json()["shadow_provider"] is None
