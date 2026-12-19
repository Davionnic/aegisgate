"""Tenant creation rejects names that are only whitespace."""

from __future__ import annotations

import httpx
import pytest


@pytest.mark.parametrize("name", ["   ", "\t\t", " \n "])
async def test_tenant_rejects_whitespace_only_name(async_client: httpx.AsyncClient, name: str):
    resp = await async_client.post(
        "/api/v1/tenants", json={"name": name, "slug": "blank-name-tenant"}
    )
    assert resp.status_code == 422, resp.text
    tenants = (await async_client.get("/api/v1/tenants")).json()
    assert all(t["slug"] != "blank-name-tenant" for t in tenants)


async def test_tenant_name_is_stored_trimmed(async_client: httpx.AsyncClient):
    resp = await async_client.post(
        "/api/v1/tenants", json={"name": "  Acme Research  ", "slug": "acme-research"}
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["name"] == "Acme Research"
