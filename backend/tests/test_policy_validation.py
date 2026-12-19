"""Routing policies must reject unknown strategies, PII modes, and providers."""

from __future__ import annotations

import httpx
import pytest


@pytest.mark.parametrize(
    "field,value",
    [
        ("strategy", "fastest"),
        ("pii_mode", "nope"),
        ("primary_provider", "banana"),
        ("fallback_chain", ["groq", "nope"]),
        ("shadow_provider", "ghost"),
    ],
)
async def test_create_policy_rejects_unknown_values(async_client: httpx.AsyncClient, field, value):
    body = {"slug": "bad-policy", "name": "Bad Policy", field: value}
    resp = await async_client.post("/api/v1/policies", json=body)
    assert resp.status_code == 422, resp.text
    assert field in resp.text


async def test_create_policy_normalizes_case_and_accepts_valid_values(
    async_client: httpx.AsyncClient,
):
    resp = await async_client.post(
        "/api/v1/policies",
        json={
            "slug": "good-policy",
            "name": "Good Policy",
            "strategy": "Lowest_Latency",
            "pii_mode": "REDACT_ONLY",
            "primary_provider": "Groq",
            "fallback_chain": ["openai", "mock"],
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["strategy"] == "lowest_latency"
    assert data["pii_mode"] == "redact_only"
    assert data["primary_provider"] == "groq"


@pytest.mark.parametrize(
    "patch", [{"strategy": "weird"}, {"pii_mode": "mask"}, {"fallback_chain": ["x"]}]
)
async def test_update_policy_rejects_unknown_values(async_client: httpx.AsyncClient, patch):
    resp = await async_client.patch("/api/v1/policies/balanced-prod", json=patch)
    assert resp.status_code == 422, resp.text
    current = (await async_client.get("/api/v1/policies")).json()
    balanced = next(p for p in current if p["slug"] == "balanced-prod")
    assert balanced["strategy"] == "priority"


async def test_update_policy_partial_valid_change(async_client: httpx.AsyncClient):
    resp = await async_client.patch(
        "/api/v1/policies/balanced-prod", json={"strategy": "lowest_cost"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["strategy"] == "lowest_cost"
