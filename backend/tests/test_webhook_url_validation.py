"""Webhook registration only accepts absolute http(s) URLs."""

from __future__ import annotations

import httpx
import pytest


async def _tenant_id(client: httpx.AsyncClient) -> str:
    return (await client.get("/api/v1/tenants")).json()[0]["id"]


@pytest.mark.parametrize(
    "url", ["not a url", "ftp://example.com/hook", "https://", "example.com/hook"]
)
async def test_webhook_rejects_non_http_urls(async_client: httpx.AsyncClient, url: str):
    resp = await async_client.post(
        "/api/v1/webhooks",
        json={"tenant_id": await _tenant_id(async_client), "url": url, "secret": "12345678"},
    )
    assert resp.status_code == 422, resp.text


async def test_webhook_accepts_https_url_and_trims_whitespace(async_client: httpx.AsyncClient):
    resp = await async_client.post(
        "/api/v1/webhooks",
        json={
            "tenant_id": await _tenant_id(async_client),
            "url": "  https://hooks.example.com/aegis  ",
            "secret": "12345678",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["url"] == "https://hooks.example.com/aegis"


@pytest.mark.parametrize("events", [[], ["   "], ["budget.threshold", ""]])
async def test_webhook_rejects_empty_or_blank_events(
    async_client: httpx.AsyncClient, events: list[str]
):
    resp = await async_client.post(
        "/api/v1/webhooks",
        json={
            "tenant_id": await _tenant_id(async_client),
            "url": "https://hooks.example.com/aegis",
            "secret": "12345678",
            "events": events,
        },
    )
    assert resp.status_code == 422, resp.text


async def test_webhook_normalizes_and_deduplicates_events(async_client: httpx.AsyncClient):
    resp = await async_client.post(
        "/api/v1/webhooks",
        json={
            "tenant_id": await _tenant_id(async_client),
            "url": "https://hooks.example.com/aegis",
            "secret": "12345678",
            "events": [" Budget.Threshold ", "circuit.opened", "budget.threshold"],
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["events"] == ["budget.threshold", "circuit.opened"]
