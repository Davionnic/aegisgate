"""Virtual key creation validates scopes and the default policy slug."""

from __future__ import annotations

import httpx
import pytest


async def _tenant_id(client: httpx.AsyncClient) -> str:
    return (await client.get("/api/v1/tenants")).json()[0]["id"]


async def test_key_rejects_unknown_scope(async_client: httpx.AsyncClient):
    resp = await async_client.post(
        "/api/v1/keys",
        json={"tenant_id": await _tenant_id(async_client), "name": "typo key", "scopes": ["chatt"]},
    )
    assert resp.status_code == 422, resp.text
    assert "chatt" in resp.text


async def test_key_rejects_empty_scopes(async_client: httpx.AsyncClient):
    resp = await async_client.post(
        "/api/v1/keys",
        json={"tenant_id": await _tenant_id(async_client), "name": "no scopes", "scopes": []},
    )
    assert resp.status_code == 422, resp.text


async def test_key_normalizes_and_deduplicates_scopes(async_client: httpx.AsyncClient):
    resp = await async_client.post(
        "/api/v1/keys",
        json={
            "tenant_id": await _tenant_id(async_client),
            "name": "mixed scopes",
            "scopes": ["Chat", "chat", "telemetry:read"],
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["scopes"] == ["chat", "telemetry:read"]


async def test_key_rejects_missing_default_policy(async_client: httpx.AsyncClient):
    resp = await async_client.post(
        "/api/v1/keys",
        json={
            "tenant_id": await _tenant_id(async_client),
            "name": "bad policy key",
            "default_policy_slug": "does-not-exist",
        },
    )
    assert resp.status_code == 404, resp.text
    assert "does-not-exist" in resp.json()["detail"]
    keys = (await async_client.get("/api/v1/keys")).json()
    assert all(k["name"] != "bad policy key" for k in keys)


@pytest.mark.parametrize("policy", ["balanced-prod"])
async def test_key_with_existing_default_policy_is_created(async_client: httpx.AsyncClient, policy):
    resp = await async_client.post(
        "/api/v1/keys",
        json={
            "tenant_id": await _tenant_id(async_client),
            "name": "ok key",
            "default_policy_slug": policy,
        },
    )
    assert resp.status_code == 201, resp.text
