"""Exercise virtual-key rotation through the actual control and data planes."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from aegisgate.config import Settings
from aegisgate.db.models import RequestLog, VirtualKey
from aegisgate.db.session import create_engine_and_sessionmaker
from aegisgate.finops.auth import hash_api_key
from aegisgate.seed import DEMO_API_KEY


async def _mint(client: httpx.AsyncClient) -> dict:
    tenant = await client.post(
        "/api/v1/tenants",
        json={"name": "Rotation Lab", "slug": "rotation-lab", "monthly_budget_usd": 50},
    )
    assert tenant.status_code == 201
    key = await client.post(
        "/api/v1/keys",
        json={
            "tenant_id": tenant.json()["id"],
            "name": "Integration key",
            "rpm_limit": 20,
            "tpm_limit": 3000,
            "monthly_budget_usd": 10,
            "scopes": ["chat"],
            "default_policy_slug": "balanced-prod",
        },
    )
    assert key.status_code == 201
    return key.json()


async def _chat(client: httpx.AsyncClient, key: str, message: str) -> httpx.Response:
    return await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": "aegis-balanced",
            "messages": [{"role": "user", "content": message}],
            "aegis_cache_bypass": True,
        },
    )


@pytest.mark.asyncio
async def test_rotate_preserves_accounting_and_rejects_old_secret(
    async_client: httpx.AsyncClient, test_settings: Settings
) -> None:
    minted = await _mint(async_client)
    key_id = minted["id"]
    old = minted["raw_key"]
    first = await _chat(async_client, old, "Explain observability in a sentence.")
    assert first.status_code == 200
    listed = await async_client.get("/api/v1/keys", params={"tenant_id": minted["tenant_id"]})
    before = listed.json()[0]
    assert before["spent_usd"] > 0
    assert before["last_used_at"] is not None

    result = await async_client.post(f"/api/v1/keys/{key_id}/rotate")
    assert result.status_code == 200
    assert result.headers["Cache-Control"] == "no-store"
    rotated = result.json()
    replacement = rotated.pop("raw_key")
    assert replacement != old
    assert replacement.startswith("ag_live_")
    assert rotated["key_prefix"] == replacement[:16]
    assert rotated["key_prefix"] != before["key_prefix"]
    for field in before:
        if field != "key_prefix":
            assert rotated[field] == before[field], field
    assert (await _chat(async_client, old, "Old key must fail.")).status_code == 401
    second = await _chat(async_client, replacement, "Explain budget monitoring in a sentence.")
    assert second.status_code == 200
    after = (await async_client.get(
        "/api/v1/keys", params={"tenant_id": minted["tenant_id"]}
    )).json()
    assert len(after) == 1
    assert after[0]["spent_usd"] > before["spent_usd"]
    assert "raw_key" not in after[0] and "key_hash" not in after[0]

    engine, factory = create_engine_and_sessionmaker(test_settings.database_url)
    try:
        async with factory() as db:
            stored = await db.get(VirtualKey, key_id)
            assert stored is not None and stored.key_hash == hash_api_key(replacement)
            rows = (await db.execute(
                select(RequestLog).where(
                    RequestLog.trace_id.in_([
                        first.headers["X-Aegis-Trace-Id"], second.headers["X-Aegis-Trace-Id"]
                    ])
                )
            )).scalars().all()
            assert len(rows) == 2 and all(row.key_id == key_id for row in rows)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_rotate_keeps_revocation_and_protects_demo(async_client: httpx.AsyncClient) -> None:
    minted = await _mint(async_client)
    key_id = minted["id"]
    assert (await async_client.post(f"/api/v1/keys/{key_id}/toggle")).json()["is_active"] is False
    result = await async_client.post(f"/api/v1/keys/{key_id}/rotate")
    assert result.status_code == 200
    assert result.json()["is_active"] is False
    new = result.json()["raw_key"]
    assert (await _chat(async_client, new, "Still revoked.")).status_code == 401
    assert (await async_client.post(f"/api/v1/keys/{key_id}/toggle")).json()["is_active"] is True
    assert (await _chat(async_client, minted["raw_key"], "Old remains invalid.")).status_code == 401
    assert (await _chat(async_client, new, "New secret now active.")).status_code == 200
    assert (await async_client.post("/api/v1/keys/unknown/rotate")).status_code == 404
    demo = next(
        key for key in (await async_client.get("/api/v1/keys")).json()
        if key["key_prefix"] == DEMO_API_KEY[:16]
    )
    assert (await async_client.post(f"/api/v1/keys/{demo['id']}/rotate")).status_code == 409
    assert (await _chat(async_client, DEMO_API_KEY, "Demo stays usable.")).status_code == 200
