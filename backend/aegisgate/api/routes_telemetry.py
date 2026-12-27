"""Telemetry analytics, trace waterfalls, cache stats, demo credentials, and live SSE feed."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aegisgate.api.deps import get_db_session, get_gateway
from aegisgate.core.gateway import GatewayService
from aegisgate.db.models import RequestLog, RoutingPolicy
from aegisgate.domain.enums import CacheHitTier, GuardrailAction
from aegisgate.schemas.analytics import (
    CacheStatsRead,
    DemoCredentialsRead,
    OverviewMetricsRead,
    ProviderMatrixRow,
    TimeSeriesBucket,
    TraceDetailRead,
    TraceSummaryRead,
)
from aegisgate.seed import DEMO_API_KEY, DEMO_TENANT_SLUG

router = APIRouter(prefix="/api/v1", tags=["telemetry-and-analytics"])


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


@router.get("/demo-credentials", response_model=DemoCredentialsRead)
async def get_demo_credentials(
    session: AsyncSession = Depends(get_db_session),
) -> DemoCredentialsRead:
    """Return pre-seeded demo virtual key and policies for zero-friction UI playground boot."""
    policies = (
        await session.execute(select(RoutingPolicy).order_by(RoutingPolicy.created_at.asc()))
    ).scalars().all()
    slugs = [p.slug for p in policies]
    fallback_slug = slugs[0] if slugs else "balanced-prod"
    default_slug = next((p.slug for p in policies if p.is_default), fallback_slug)
    return DemoCredentialsRead(
        demo_api_key=DEMO_API_KEY,
        demo_tenant_slug=DEMO_TENANT_SLUG,
        default_policy_slug=default_slug,
        policies=slugs,
    )


@router.get("/analytics/overview", response_model=OverviewMetricsRead)
async def get_analytics_overview(
    session: AsyncSession = Depends(get_db_session),
    gateway: GatewayService = Depends(get_gateway),
) -> OverviewMetricsRead:
    """Aggregate KPIs, provider health matrix, and bucketed latency/cache series."""
    logs = (
        await session.execute(select(RequestLog).order_by(RequestLog.created_at.asc()))
    ).scalars().all()
    total = len(logs)
    if total == 0:
        return OverviewMetricsRead(
            total_requests=0,
            cache_hit_rate=0.0,
            l1_hits=0,
            l2_semantic_hits=0,
            avg_latency_ms=0.0,
            p95_latency_ms=0.0,
            avg_ttft_ms=0.0,
            failover_recoveries=0,
            guardrail_blocks=0,
            pii_tokens_redacted=0,
            total_cost_usd=0.0,
            total_saved_usd=0.0,
            provider_matrix=[],
            series=[],
        )

    l1_hits = sum(1 for row in logs if row.cache_tier == "l1_exact")
    l2_hits = sum(1 for row in logs if row.cache_tier == "l2_semantic")
    latencies = [row.total_latency_ms for row in logs]
    ttfts = [row.ttft_ms for row in logs]

    by_provider: dict[str, list[RequestLog]] = defaultdict(list)
    for row in logs:
        by_provider[row.provider_used].append(row)

    provider_matrix: list[ProviderMatrixRow] = []
    for prov, items in sorted(by_provider.items()):
        count = len(items)
        errors = sum(1 for x in items if x.status_code >= 400)
        circuit_state = (
            "active"
            if prov == "firewall"
            else "unavailable"
            if prov == "gateway"
            else gateway.circuit_registry.get_stats(prov).state.value
        )
        provider_matrix.append(
            ProviderMatrixRow(
                provider=prov,
                requests=count,
                avg_latency_ms=round(sum(x.total_latency_ms for x in items) / count, 2),
                avg_ttft_ms=round(sum(x.ttft_ms for x in items) / count, 2),
                error_rate=round(errors / count, 4),
                total_cost_usd=round(sum(x.cost_usd for x in items), 6),
                circuit_state=circuit_state,
            )
        )

    bucket_count = min(10, total)
    chunk_size = max(1, (total + bucket_count - 1) // bucket_count)
    series: list[TimeSeriesBucket] = []
    for idx in range(0, total, chunk_size):
        chunk = logs[idx : idx + chunk_size]
        label = chunk[-1].created_at.strftime("%H:%M")
        series.append(
            TimeSeriesBucket(
                label=label,
                requests=len(chunk),
                cache_hits=sum(1 for x in chunk if x.cache_tier in ("l1_exact", "l2_semantic")),
                avg_latency_ms=round(sum(x.total_latency_ms for x in chunk) / len(chunk), 2),
                blocked=sum(1 for x in chunk if x.guardrail_action == "blocked"),
            )
        )

    return OverviewMetricsRead(
        total_requests=total,
        cache_hit_rate=round((l1_hits + l2_hits) / total, 4),
        l1_hits=l1_hits,
        l2_semantic_hits=l2_hits,
        avg_latency_ms=round(sum(latencies) / total, 2),
        p95_latency_ms=_percentile(latencies, 95.0),
        avg_ttft_ms=round(sum(ttfts) / total, 2),
        failover_recoveries=sum(1 for row in logs if row.failover_count > 0),
        guardrail_blocks=sum(1 for row in logs if row.guardrail_action == "blocked"),
        pii_tokens_redacted=sum(row.pii_redactions for row in logs),
        total_cost_usd=round(sum(row.cost_usd for row in logs), 6),
        total_saved_usd=round(sum(row.saved_cost_usd for row in logs), 6),
        provider_matrix=provider_matrix,
        series=series,
    )


@router.get("/traces", response_model=list[TraceSummaryRead])
async def list_traces(
    limit: int = Query(default=50, ge=1, le=200),
    provider: str | None = None,
    cache_tier: CacheHitTier | None = None,
    guardrail_action: GuardrailAction | None = None,
    session: AsyncSession = Depends(get_db_session),
) -> list[RequestLog]:
    """List recent gateway traces with optional filtering."""
    stmt = select(RequestLog).order_by(RequestLog.created_at.desc()).limit(limit)
    if provider:
        stmt = stmt.where(RequestLog.provider_used == provider)
    if cache_tier is not None:
        stmt = stmt.where(RequestLog.cache_tier == cache_tier.value)
    if guardrail_action is not None:
        stmt = stmt.where(RequestLog.guardrail_action == guardrail_action.value)
    return list((await session.execute(stmt)).scalars().all())


@router.get("/traces/{trace_id}", response_model=TraceDetailRead)
async def get_trace_detail(
    trace_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> RequestLog:
    """Return full trace detail including span waterfall JSON."""
    row = (
        await session.execute(select(RequestLog).where(RequestLog.trace_id == trace_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Trace '{trace_id}' not found")
    return row


@router.get("/cache/stats", response_model=CacheStatsRead)
async def get_cache_stats(gateway: GatewayService = Depends(get_gateway)) -> CacheStatsRead:
    """Return live L1 exact and L2 semantic cache statistics."""
    raw = gateway.cache.stats()
    return CacheStatsRead(
        l1_entries=int(raw["l1_entries"]),
        l1_hits=int(raw["l1_hits"]),
        l1_misses=int(raw["l1_misses"]),
        l2_entries=int(raw["l2_entries"]),
        l2_hits=int(raw["l2_hits"]),
        l2_misses=int(raw["l2_misses"]),
        combined_hit_rate=float(raw["combined_hit_rate"]),
    )


@router.post("/cache/flush")
async def flush_cache(gateway: GatewayService = Depends(get_gateway)) -> dict[str, bool]:
    """Flush all L1 and L2 cache entries."""
    gateway.cache.flush()
    return {"flushed": True}


@router.get("/events/stream")
async def stream_telemetry_events(
    gateway: GatewayService = Depends(get_gateway),
) -> StreamingResponse:
    """Server-Sent Events live telemetry stream for the Command Center ticker."""

    async def _event_generator() -> AsyncIterator[str]:
        queue = await gateway.event_bus.subscribe_queue()
        try:
            seen_trace_ids: set[str] = set()
            for recent in gateway.event_bus.recent_events(limit=8):
                trace_id = recent.get("trace_id") if isinstance(recent, dict) else None
                if isinstance(trace_id, str):
                    seen_trace_ids.add(trace_id)
                yield f"data: {json.dumps(recent)}\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    trace_id = event.get("trace_id") if isinstance(event, dict) else None
                    if isinstance(trace_id, str):
                        if trace_id in seen_trace_ids:
                            continue
                        seen_trace_ids.add(trace_id)
                    yield f"data: {json.dumps(event)}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
                except asyncio.CancelledError:
                    break
        finally:
            gateway.event_bus.unsubscribe_queue(queue)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
