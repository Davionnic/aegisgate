"""Telemetry overview regression tests."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from aegisgate.db.models import RequestLog, Tenant, VirtualKey


@pytest.mark.asyncio
async def test_analytics_overview_does_not_pollute_circuit_registry_with_gateway(
    async_client: httpx.AsyncClient,
) -> None:
    app = async_client._transport.app  # type: ignore[attr-defined]
    gateway = app.state.gateway
    session_factory = app.state.session_factory

    async with session_factory() as session:
        tenant = (await session.execute(select(Tenant))).scalars().first()
        vkey = (await session.execute(select(VirtualKey))).scalars().first()
        assert tenant is not None and vkey is not None
        session.add(
            RequestLog(
                trace_id="tr_gw_synthetic_503",
                tenant_id=tenant.id,
                key_id=vkey.id,
                policy_slug="balanced-prod",
                model_requested="aegis-balanced",
                provider_used="gateway",
                model_used="aegis-balanced",
                status_code=503,
                stream=False,
                cache_tier="miss",
                prompt_tokens=10,
                completion_tokens=0,
                cost_usd=0.0,
                saved_cost_usd=0.0,
                ttft_ms=1.0,
                total_latency_ms=1.0,
                failover_count=0,
                pii_redactions=0,
                guardrail_action="allow",
                guardrail_reason="All providers disabled",
                prompt_preview="hi",
                response_preview="",
                spans_json="[]",
            )
        )
        await session.commit()

    resp = await async_client.get("/api/v1/analytics/overview")
    assert resp.status_code == 200
    rows = {r["provider"]: r for r in resp.json()["provider_matrix"]}
    assert rows["gateway"]["circuit_state"] == "unavailable"
    assert "gateway" not in gateway.circuit_registry.snapshot()


@pytest.mark.asyncio
async def test_stream_telemetry_subscribes_before_snapshot_and_deduplicates(
    async_client: httpx.AsyncClient,
) -> None:
    from unittest import mock

    from aegisgate.api.routes_telemetry import stream_telemetry_events

    app = async_client._transport.app  # type: ignore[attr-defined]
    gateway = app.state.gateway
    call_order: list[str] = []
    orig_sub = gateway.event_bus.subscribe_queue
    orig_recent = gateway.event_bus.recent_events

    event = {"trace_id": "tr_dedup_test", "status_code": 200}
    async def _tracked_sub_capture():
        call_order.append("subscribe")
        return await orig_sub()

    def _tracked_recent_overlap(limit: int = 8):
        call_order.append("recent")
        gateway.event_bus.publish(event)
        return orig_recent(limit=limit)

    with (
        mock.patch.object(gateway.event_bus, "subscribe_queue", side_effect=_tracked_sub_capture),
        mock.patch.object(gateway.event_bus, "recent_events", side_effect=_tracked_recent_overlap),
    ):
        resp = await stream_telemetry_events(gateway=gateway)
        agen = resp.body_iterator
        first = await anext(agen)
        gateway.event_bus.publish({"trace_id": "tr_live_next", "status_code": 200})
        second = await anext(agen)
        await agen.aclose()

    assert call_order[:2] == ["subscribe", "recent"]
    assert "tr_dedup_test" in first
    assert "tr_live_next" in second
