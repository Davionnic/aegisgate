"""Validation tests for POST /api/v1/guardrails/inspect."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
async def test_guardrail_inspect_rejects_blank_text(async_client: AsyncClient, blank: str) -> None:
    resp = await async_client.post("/api/v1/guardrails/inspect", json={"text": blank})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_guardrail_inspect_rejects_invalid_pii_mode(async_client: AsyncClient) -> None:
    resp = await async_client.post(
        "/api/v1/guardrails/inspect",
        json={"text": "Contact jane@example.com", "pii_mode": "invalid_mode"},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_guardrail_inspect_normalizes_valid_pii_mode(async_client: AsyncClient) -> None:
    resp = await async_client.post(
        "/api/v1/guardrails/inspect",
        json={"text": "Contact jane@example.com", "pii_mode": " REDACT_ONLY "},
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "redacted"
