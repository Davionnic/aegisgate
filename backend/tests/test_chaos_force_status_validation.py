"""Chaos fault injection only accepts HTTP error status codes."""

from __future__ import annotations

import httpx
import pytest


@pytest.mark.parametrize("status", [42, 200, 399, 600, -1])
async def test_force_status_rejects_non_error_codes(async_client: httpx.AsyncClient, status: int):
    resp = await async_client.patch(
        "/api/v1/providers/mock/chaos", json={"chaos_force_status": status}
    )
    assert resp.status_code == 422, resp.text
    providers = (await async_client.get("/api/v1/providers")).json()
    mock = next(p for p in providers if p["provider"] == "mock")
    assert mock["chaos_force_status"] is None


async def test_force_status_accepts_error_code_and_null_clears_it(async_client: httpx.AsyncClient):
    resp = await async_client.patch(
        "/api/v1/providers/mock/chaos", json={"chaos_force_status": 503}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["chaos_force_status"] == 503

    cleared = await async_client.patch(
        "/api/v1/providers/mock/chaos", json={"chaos_force_status": None}
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["chaos_force_status"] is None


@pytest.mark.parametrize(
    "field_name", ["enabled", "weight", "chaos_error_rate", "chaos_latency_ms"]
)
async def test_chaos_patch_rejects_null_for_non_nullable_fields(
    async_client: httpx.AsyncClient, field_name: str
):
    resp = await async_client.patch(
        "/api/v1/providers/mock/chaos", json={field_name: None}
    )
    assert resp.status_code == 422, resp.text
    assert field_name in resp.text
