"""Tests for enum query validation on GET /api/v1/traces."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_list_traces_rejects_invalid_cache_tier(async_client: AsyncClient) -> None:
    resp = await async_client.get("/api/v1/traces?cache_tier=unknown")
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_list_traces_rejects_invalid_guardrail_action(async_client: AsyncClient) -> None:
    resp = await async_client.get("/api/v1/traces?guardrail_action=unknown")
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_list_traces_accepts_valid_filters(async_client: AsyncClient) -> None:
    resp = await async_client.get("/api/v1/traces?cache_tier=l1_exact&guardrail_action=allow")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)
