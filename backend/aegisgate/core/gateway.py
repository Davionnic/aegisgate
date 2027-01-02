"""Master GatewayService orchestrating auth, limits, guardrails, caching, routing, and SSE."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisgate.cache.exact import CachedPayload
from aegisgate.cache.manager import TwoTierCacheManager
from aegisgate.config import Settings
from aegisgate.core.event_bus import TelemetryEventBus
from aegisgate.core.trace import SpanCollector
from aegisgate.db.base import utcnow
from aegisgate.db.models import (
    ProviderEndpointConfig,
    RequestLog,
    RoutingPolicy,
    Tenant,
    VirtualKey,
    WebhookEndpoint,
)
from aegisgate.domain.enums import (
    CacheHitTier,
    GuardrailAction,
    KeyScope,
    PIIMode,
    ProviderName,
    RoutingStrategy,
)
from aegisgate.domain.types import (
    ChatTurn,
    GatewayExecutionResult,
    InternalChatRequest,
    ProviderClientError,
    ProviderTransientError,
    SpanEvent,
)
from aegisgate.finops.auth import has_scope, hash_api_key
from aegisgate.finops.budget import BudgetEnforcer
from aegisgate.finops.rate_limiter import SlidingWindowRateLimiter
from aegisgate.finops.webhooks import WebhookDispatcher
from aegisgate.guardrails.pipeline import GuardrailFirewall
from aegisgate.providers.pricing import (
    calculate_cost_usd,
    estimate_messages_tokens,
    estimate_tokens,
)
from aegisgate.providers.registry import ProviderRegistry
from aegisgate.routing.circuit_breaker import CircuitBreakerRegistry
from aegisgate.routing.executor import FailoverExecutor
from aegisgate.routing.selector import SmartRouter
from aegisgate.schemas.openai_compat import (
    ChatCompletionRequest,
    ChatCompletionStreamChoice,
    ChatCompletionStreamChunk,
    ChatDeltaMessage,
)


class GatewayError(Exception):
    """Structured gateway error mapped to HTTP status codes and response headers."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers or {}


@dataclass(slots=True)
class StreamSession:
    """Prepared SSE streaming session with initial telemetry headers and chunk generator."""

    trace_id: str
    headers: dict[str, str]
    chunks: AsyncIterator[str]


@dataclass(slots=True)
class _PreparedContext:
    trace_id: str
    completion_id: str
    created: int
    collector: SpanCollector
    tenant: Tenant
    vkey: VirtualKey
    policy: RoutingPolicy
    internal_req: InternalChatRequest
    pii_mode: PIIMode
    guardrail_action: GuardrailAction
    guardrail_reason: str | None
    vault_map: dict[str, str]
    pii_redactions: int
    prompt_preview: str
    candidates: list[ProviderName]
    shadow_provider: ProviderName | None
    extra_spans: list[SpanEvent] = field(default_factory=list)


def _coerce_provider(value: str) -> ProviderName:
    try:
        return ProviderName(value.strip().lower())
    except ValueError:
        return ProviderName.MOCK


def _coerce_strategy(value: str) -> RoutingStrategy:
    try:
        return RoutingStrategy(value.strip().lower())
    except ValueError:
        return RoutingStrategy.PRIORITY


def _coerce_pii_mode(value: str) -> PIIMode:
    try:
        return PIIMode(value.strip().lower())
    except ValueError:
        return PIIMode.VAULT_REHYDRATE


class GatewayService:
    """Central runtime coordinator for AegisGate traffic and control-plane state."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        provider_registry: ProviderRegistry | None = None,
        circuit_registry: CircuitBreakerRegistry | None = None,
        cache_manager: TwoTierCacheManager | None = None,
        firewall: GuardrailFirewall | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
        event_bus: TelemetryEventBus | None = None,
        webhook_dispatcher: WebhookDispatcher | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.provider_registry = provider_registry or ProviderRegistry(settings)
        self.circuit_registry = circuit_registry or CircuitBreakerRegistry(
            failure_threshold=settings.circuit_failure_threshold,
            recovery_seconds=settings.circuit_recovery_seconds,
        )
        self.router = SmartRouter()
        self.executor = FailoverExecutor(
            provider_registry=self.provider_registry,
            circuit_registry=self.circuit_registry,
            router=self.router,
        )
        self.cache = cache_manager or TwoTierCacheManager(
            default_ttl_seconds=settings.default_cache_ttl_seconds,
        )
        self.firewall = firewall or GuardrailFirewall()
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
        self.event_bus = event_bus or TelemetryEventBus()
        self.webhooks = webhook_dispatcher or WebhookDispatcher(deliver_http=False)

    def reset_runtime_state(self) -> None:
        """Clear in-memory caches, rate limits, circuits, chaos, and event bus."""
        self.cache.flush()
        self.rate_limiter.reset()
        self.circuit_registry.reset_all()
        self.provider_registry.reset_all_chaos()
        self.event_bus.clear()

    async def sync_chaos_from_db(self, session: AsyncSession) -> None:
        """Synchronize provider chaos settings from DB into ProviderRegistry."""
        rows = (await session.execute(select(ProviderEndpointConfig))).scalars().all()
        for row in rows:
            self.provider_registry.update_chaos(
                row.provider,
                error_rate=row.chaos_error_rate,
                added_latency_ms=row.chaos_latency_ms,
                force_status=row.chaos_force_status,
            )

    async def _authenticate_key(
        self,
        session: AsyncSession,
        raw_api_key: str,
    ) -> tuple[VirtualKey, Tenant]:
        if not raw_api_key:
            raise GatewayError(401, "missing_api_key", "Missing Authorization Bearer virtual key")
        key_hash = hash_api_key(raw_api_key)
        vkey = (
            await session.execute(select(VirtualKey).where(VirtualKey.key_hash == key_hash))
        ).scalar_one_or_none()
        if vkey is None or not vkey.is_active:
            raise GatewayError(401, "invalid_api_key", "Virtual API key is invalid or revoked")
        if not has_scope(vkey.scopes, KeyScope.CHAT.value):
            raise GatewayError(403, "insufficient_scope", "Virtual key lacks 'chat' scope")
        tenant = (
            await session.execute(select(Tenant).where(Tenant.id == vkey.tenant_id))
        ).scalar_one_or_none()
        if tenant is None or not tenant.is_active:
            raise GatewayError(403, "tenant_inactive", "Tenant workspace is inactive")
        return vkey, tenant

    async def _resolve_policy(
        self,
        session: AsyncSession,
        requested_slug: str | None,
        fallback_slug: str,
    ) -> RoutingPolicy:
        slug = requested_slug or fallback_slug
        policy = (
            await session.execute(select(RoutingPolicy).where(RoutingPolicy.slug == slug))
        ).scalar_one_or_none()
        if policy is not None:
            return policy
        default_policy = (
            await session.execute(
                select(RoutingPolicy).where(RoutingPolicy.is_default.is_(True))
            )
        ).scalar_one_or_none()
        if default_policy is not None:
            return default_policy
        any_policy = (await session.execute(select(RoutingPolicy))).scalars().first()
        if any_policy is None:
            raise GatewayError(500, "no_routing_policy", "No routing policy configured")
        return any_policy

    async def _record_log_and_spend(
        self,
        *,
        trace_id: str,
        tenant_id: str,
        key_id: str,
        policy_slug: str,
        model_requested: str,
        provider_used: str,
        model_used: str,
        status_code: int,
        stream: bool,
        cache_tier: CacheHitTier,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        saved_cost_usd: float,
        ttft_ms: float,
        total_latency_ms: float,
        failover_count: int,
        pii_redactions: int,
        guardrail_action: GuardrailAction,
        guardrail_reason: str | None,
        prompt_preview: str,
        response_preview: str,
        spans: list[SpanEvent],
    ) -> None:
        async with self.session_factory() as session:
            log = RequestLog(
                trace_id=trace_id,
                tenant_id=tenant_id,
                key_id=key_id,
                policy_slug=policy_slug,
                model_requested=model_requested,
                provider_used=provider_used,
                model_used=model_used,
                status_code=status_code,
                stream=stream,
                cache_tier=cache_tier.value,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=round(cost_usd, 6),
                saved_cost_usd=round(saved_cost_usd, 6),
                ttft_ms=round(ttft_ms, 3),
                total_latency_ms=round(total_latency_ms, 3),
                failover_count=failover_count,
                pii_redactions=pii_redactions,
                guardrail_action=guardrail_action.value,
                guardrail_reason=guardrail_reason,
                prompt_preview=prompt_preview[:240],
                response_preview=response_preview[:360],
                spans_json=[s.to_dict() for s in spans],
            )
            session.add(log)

            rounded_cost = round(cost_usd, 6)
            await session.execute(
                update(VirtualKey)
                .where(VirtualKey.id == key_id)
                .values(spent_usd=VirtualKey.spent_usd + rounded_cost, last_used_at=utcnow())
            )
            await session.execute(
                update(Tenant)
                .where(Tenant.id == tenant_id)
                .values(spent_usd=Tenant.spent_usd + rounded_cost)
            )

            await session.commit()

            if guardrail_action == GuardrailAction.BLOCKED:
                await self._dispatch_tenant_webhooks(
                    session,
                    tenant_id=tenant_id,
                    event_type="guardrail.blocked",
                    payload={
                        "trace_id": trace_id,
                        "reason": guardrail_reason or "Guardrail block",
                    },
                )

        self.event_bus.publish(
            {
                "trace_id": trace_id,
                "policy_slug": policy_slug,
                "provider_used": provider_used,
                "model_used": model_used,
                "status_code": status_code,
                "stream": stream,
                "cache_tier": cache_tier.value,
                "ttft_ms": round(ttft_ms, 2),
                "total_latency_ms": round(total_latency_ms, 2),
                "failover_count": failover_count,
                "pii_redactions": pii_redactions,
                "guardrail_action": guardrail_action.value,
                "cost_usd": round(cost_usd, 6),
                "saved_cost_usd": round(saved_cost_usd, 6),
                "prompt_preview": prompt_preview[:140],
                "created_at": utcnow().isoformat(),
            }
        )

    async def _dispatch_tenant_webhooks(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        hooks = (
            await session.execute(
                select(WebhookEndpoint).where(
                    WebhookEndpoint.tenant_id == tenant_id,
                    WebhookEndpoint.is_active.is_(True),
                )
            )
        ).scalars().all()
        for hook in hooks:
            if event_type in hook.events:
                await self.webhooks.dispatch(
                    url=hook.url,
                    secret=hook.secret,
                    event_type=event_type,
                    payload=payload,
                )

    async def _prepare(
        self,
        payload: ChatCompletionRequest,
        raw_api_key: str,
        *,
        policy_header: str | None = None,
        cache_bypass_header: bool = False,
    ) -> _PreparedContext:
        trace_id = f"tr_{uuid4().hex[:16]}"
        completion_id = f"chatcmpl-{uuid4().hex[:14]}"
        created = int(time.time())
        collector = SpanCollector()
        turns = [ChatTurn(role=m.role, content=m.content) for m in payload.messages]

        async with self.session_factory() as session:
            with collector.span("auth_virtual_key") as attrs:
                vkey, tenant = await self._authenticate_key(session, raw_api_key)
                attrs["tenant_slug"] = tenant.slug
                attrs["key_prefix"] = vkey.key_prefix

            policy = await self._resolve_policy(
                session,
                policy_header or payload.aegis_policy,
                vkey.default_policy_slug,
            )

            with collector.span("finops_budget_check") as attrs:
                budget = BudgetEnforcer.check(
                    tenant_budget=tenant.monthly_budget_usd,
                    tenant_spent=tenant.spent_usd,
                    key_budget=vkey.monthly_budget_usd,
                    key_spent=vkey.spent_usd,
                )
                attrs["allowed"] = budget.allowed
                attrs["utilization_pct"] = budget.utilization_pct
                if not budget.allowed:
                    raise GatewayError(
                        402,
                        "budget_exceeded",
                        budget.reason or "Monthly USD budget exhausted",
                    )

            estimated_tokens = estimate_messages_tokens(turns) + min(payload.max_tokens, 256)
            with collector.span("rate_limit_check") as attrs:
                rl = self.rate_limiter.check_and_consume(
                    key_id=vkey.id,
                    rpm_limit=vkey.rpm_limit,
                    tpm_limit=vkey.tpm_limit,
                    estimated_tokens=estimated_tokens,
                )
                attrs["allowed"] = rl.allowed
                attrs["remaining_requests"] = rl.remaining_requests
                if not rl.allowed:
                    raise GatewayError(
                        429,
                        "rate_limit_exceeded",
                        rl.reason or "Rate limit exceeded",
                        headers={"Retry-After": str(max(1, int(rl.retry_after_seconds)))},
                    )

            pii_mode = _coerce_pii_mode(policy.pii_mode)
            with collector.span("guardrail_inbound") as attrs:
                decision = self.firewall.inspect_inbound(
                    turns,
                    pii_mode=pii_mode,
                    block_injections=policy.block_injections,
                    injection_threshold=policy.injection_threshold,
                )
                attrs["action"] = decision.action.value
                attrs["risk_score"] = round(decision.risk_score, 3)
                attrs["pii_count"] = len(decision.vault_map)

            sanitized_preview = next(
                (t.content for t in reversed(decision.sanitized_messages) if t.role == "user"),
                decision.sanitized_messages[-1].content if decision.sanitized_messages else "",
            )

            if decision.action == GuardrailAction.BLOCKED:
                await self._record_log_and_spend(
                    trace_id=trace_id,
                    tenant_id=tenant.id,
                    key_id=vkey.id,
                    policy_slug=policy.slug,
                    model_requested=payload.model,
                    provider_used="firewall",
                    model_used="aegis-firewall",
                    status_code=400,
                    stream=payload.stream,
                    cache_tier=CacheHitTier.BYPASSED,
                    prompt_tokens=estimate_messages_tokens(turns),
                    completion_tokens=0,
                    cost_usd=0.0,
                    saved_cost_usd=0.0,
                    ttft_ms=collector.elapsed_ms,
                    total_latency_ms=collector.elapsed_ms,
                    failover_count=0,
                    pii_redactions=len(decision.vault_map),
                    guardrail_action=GuardrailAction.BLOCKED,
                    guardrail_reason=decision.reason,
                    prompt_preview=sanitized_preview,
                    response_preview="",
                    spans=collector.spans,
                )
                raise GatewayError(
                    400,
                    "guardrail_blocked",
                    decision.reason or "Request blocked by AegisGate firewall",
                    headers={
                        "X-Aegis-Trace-Id": trace_id,
                        "X-Aegis-Guardrail": "blocked",
                    },
                )

            provider_rows = (
                await session.execute(select(ProviderEndpointConfig))
            ).scalars().all()
            enabled_providers = {r.provider for r in provider_rows if r.enabled}
            weight_map = {r.provider: r.weight for r in provider_rows}
            if policy.canary_weights:
                weight_map.update(policy.canary_weights)

            fallback_chain = [_coerce_provider(p) for p in policy.fallback_chain]
            primary = _coerce_provider(policy.primary_provider)
            candidates = self.router.order_candidates(
                strategy=_coerce_strategy(policy.strategy),
                primary=primary,
                fallback_chain=fallback_chain,
                circuit_registry=self.circuit_registry,
                provider_registry=self.provider_registry,
                weights=weight_map,
                enabled_providers=enabled_providers if provider_rows else None,
            )

        response_schema: dict[str, Any] | None = None
        if isinstance(payload.response_format, dict):
            rf_type = payload.response_format.get("type")
            json_schema = payload.response_format.get("json_schema")
            if rf_type == "json_schema":
                if not isinstance(json_schema, dict) or not isinstance(
                    json_schema.get("schema"), dict
                ):
                    raise GatewayError(
                        status_code=400,
                        code="invalid_response_format",
                        message=(
                            "response_format with type 'json_schema' requires "
                            "a 'json_schema.schema' object."
                        ),
                    )
                response_schema = json_schema["schema"]
            elif rf_type in {"text", "json_object"}:
                response_schema = {"type": rf_type}
            elif rf_type is None and isinstance(json_schema, dict) and isinstance(
                json_schema.get("schema"), dict
            ):
                response_schema = json_schema["schema"]
            else:
                raise GatewayError(
                    status_code=400,
                    code="invalid_response_format",
                    message=(
                        "response_format.type must be 'text', 'json_object', or 'json_schema'."
                    ),
                )

        internal_req = InternalChatRequest(
            trace_id=trace_id,
            tenant_id=tenant.id,
            key_id=vkey.id,
            policy_slug=policy.slug,
            model=payload.model,
            messages=decision.sanitized_messages,
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
            stream=payload.stream,
            cache_bypass=payload.aegis_cache_bypass or cache_bypass_header,
            response_schema=response_schema,
        )
        shadow = _coerce_provider(policy.shadow_provider) if policy.shadow_provider else None
        if shadow is not None and provider_rows and shadow.value not in enabled_providers:
            shadow = None

        return _PreparedContext(
            trace_id=trace_id,
            completion_id=completion_id,
            created=created,
            collector=collector,
            tenant=tenant,
            vkey=vkey,
            policy=policy,
            internal_req=internal_req,
            pii_mode=pii_mode,
            guardrail_action=decision.action,
            guardrail_reason=decision.reason,
            vault_map=decision.vault_map,
            pii_redactions=len(decision.vault_map),
            prompt_preview=sanitized_preview,
            candidates=candidates,
            shadow_provider=shadow,
        )

    @staticmethod
    def build_telemetry_headers(
        *,
        trace_id: str,
        provider: str,
        cache_tier: CacheHitTier,
        ttft_ms: float,
        failover_count: int,
        pii_redactions: int,
        cost_usd: float,
    ) -> dict[str, str]:
        """Construct standard X-Aegis-* telemetry headers."""
        return {
            "X-Aegis-Trace-Id": trace_id,
            "X-Aegis-Provider": provider,
            "X-Aegis-Cache": cache_tier.value,
            "X-Aegis-TTFT-Ms": f"{ttft_ms:.2f}",
            "X-Aegis-Failovers": str(failover_count),
            "X-Aegis-PII-Redacted": str(pii_redactions),
            "X-Aegis-Cost-USD": f"{cost_usd:.6f}",
        }

    async def execute_chat(
        self,
        payload: ChatCompletionRequest,
        raw_api_key: str,
        *,
        policy_header: str | None = None,
        cache_bypass_header: bool = False,
    ) -> tuple[GatewayExecutionResult, dict[str, str]]:
        """Run the full non-streaming gateway pipeline and return result + headers."""
        ctx = await self._prepare(
            payload,
            raw_api_key,
            policy_header=policy_header,
            cache_bypass_header=cache_bypass_header,
        )
        req = ctx.internal_req

        with ctx.collector.span("cache_lookup") as attrs:
            cache_tier, cached, similarity = self.cache.lookup(
                tenant_id=ctx.tenant.id,
                policy_slug=ctx.policy.slug,
                model=req.model,
                messages=req.messages,
                enabled=ctx.policy.cache_enabled,
                bypass=req.cache_bypass,
                temperature=req.temperature,
                semantic_threshold=ctx.policy.semantic_threshold,
                response_schema=req.response_schema,
                max_tokens=req.max_tokens,
            )
            attrs["tier"] = cache_tier.value
            attrs["similarity"] = round(similarity, 4)

        if cached is not None and cache_tier in (CacheHitTier.L1_EXACT, CacheHitTier.L2_SEMANTIC):
            with ctx.collector.span("pii_rehydrate") as attrs:
                final_content = self.firewall.rehydrate_output(
                    cached.content,
                    ctx.vault_map,
                    ctx.pii_mode,
                )
                attrs["tokens_rehydrated"] = len(ctx.vault_map)

            total_ms = ctx.collector.elapsed_ms
            saved_usd = cached.cost_usd
            await self._record_log_and_spend(
                trace_id=ctx.trace_id,
                tenant_id=ctx.tenant.id,
                key_id=ctx.vkey.id,
                policy_slug=ctx.policy.slug,
                model_requested=req.model,
                provider_used=cached.provider,
                model_used=cached.model,
                status_code=200,
                stream=False,
                cache_tier=cache_tier,
                prompt_tokens=cached.prompt_tokens,
                completion_tokens=cached.completion_tokens,
                cost_usd=0.0,
                saved_cost_usd=saved_usd,
                ttft_ms=total_ms,
                total_latency_ms=total_ms,
                failover_count=0,
                pii_redactions=ctx.pii_redactions,
                guardrail_action=ctx.guardrail_action,
                guardrail_reason=ctx.guardrail_reason,
                prompt_preview=ctx.prompt_preview,
                response_preview=final_content,
                spans=ctx.collector.spans,
            )
            result = GatewayExecutionResult(
                trace_id=ctx.trace_id,
                completion_id=ctx.completion_id,
                created=ctx.created,
                provider=_coerce_provider(cached.provider),
                model=cached.model,
                content=final_content,
                finish_reason="stop",
                prompt_tokens=cached.prompt_tokens,
                completion_tokens=cached.completion_tokens,
                cost_usd=0.0,
                ttft_ms=total_ms,
                total_latency_ms=total_ms,
                cache_tier=cache_tier,
                failover_count=0,
                pii_redactions=ctx.pii_redactions,
                guardrail_action=ctx.guardrail_action,
                guardrail_reason=ctx.guardrail_reason,
                spans=ctx.collector.spans,
            )
            headers = self.build_telemetry_headers(
                trace_id=ctx.trace_id,
                provider=cached.provider,
                cache_tier=cache_tier,
                ttft_ms=total_ms,
                failover_count=0,
                pii_redactions=ctx.pii_redactions,
                cost_usd=0.0,
            )
            return result, headers

        base_offset = ctx.collector.elapsed_ms
        try:
            completion, outcomes, attempt_spans = await self.executor.execute_complete(
                req,
                ctx.candidates,
                shadow_provider=ctx.shadow_provider,
            )
        except ProviderClientError as exc:
            await self._record_log_and_spend(
                trace_id=ctx.trace_id,
                tenant_id=ctx.tenant.id,
                key_id=ctx.vkey.id,
                policy_slug=ctx.policy.slug,
                model_requested=req.model,
                provider_used=exc.provider,
                model_used=req.model,
                status_code=exc.status_code,
                stream=False,
                cache_tier=cache_tier,
                prompt_tokens=estimate_messages_tokens(req.messages),
                completion_tokens=0,
                cost_usd=0.0,
                saved_cost_usd=0.0,
                ttft_ms=ctx.collector.elapsed_ms,
                total_latency_ms=ctx.collector.elapsed_ms,
                failover_count=0,
                pii_redactions=ctx.pii_redactions,
                guardrail_action=ctx.guardrail_action,
                guardrail_reason=exc.message,
                prompt_preview=ctx.prompt_preview,
                response_preview="",
                spans=ctx.collector.spans,
            )
            raise GatewayError(exc.status_code, "upstream_client_error", exc.message) from exc
        except ProviderTransientError as exc:
            await self._record_log_and_spend(
                trace_id=ctx.trace_id,
                tenant_id=ctx.tenant.id,
                key_id=ctx.vkey.id,
                policy_slug=ctx.policy.slug,
                model_requested=req.model,
                provider_used=exc.provider,
                model_used=req.model,
                status_code=503,
                stream=False,
                cache_tier=cache_tier,
                prompt_tokens=estimate_messages_tokens(req.messages),
                completion_tokens=0,
                cost_usd=0.0,
                saved_cost_usd=0.0,
                ttft_ms=ctx.collector.elapsed_ms,
                total_latency_ms=ctx.collector.elapsed_ms,
                failover_count=max(0, len(ctx.candidates) - 1),
                pii_redactions=ctx.pii_redactions,
                guardrail_action=ctx.guardrail_action,
                guardrail_reason=exc.message,
                prompt_preview=ctx.prompt_preview,
                response_preview="",
                spans=ctx.collector.spans,
            )
            raise GatewayError(503, "upstream_unavailable", exc.message) from exc

        for span in attempt_spans:
            ctx.collector.add_span(
                SpanEvent(
                    name=span.name,
                    start_offset_ms=base_offset + span.start_offset_ms,
                    duration_ms=span.duration_ms,
                    status=span.status,
                    attributes=span.attributes,
                )
            )

        with ctx.collector.span("guardrail_outbound") as attrs:
            out_findings = self.firewall.validate_output(
                completion.content,
                response_schema=req.response_schema,
            )
            attrs["findings"] = len(out_findings)

        effective_reason = ctx.guardrail_reason
        if out_findings:
            rules = ", ".join(sorted({f.rule for f in out_findings}))
            note = f"Outbound guardrail findings ({rules}); response not cached."
            effective_reason = f"{effective_reason}; {note}" if effective_reason else note

        if not out_findings:
            with ctx.collector.span("cache_store"):
                self.cache.store(
                    tenant_id=ctx.tenant.id,
                    policy_slug=ctx.policy.slug,
                    model=req.model,
                    messages=req.messages,
                    payload=CachedPayload(
                        content=completion.content,
                        provider=completion.provider,
                        model=completion.model,
                        prompt_tokens=completion.prompt_tokens,
                        completion_tokens=completion.completion_tokens,
                        cost_usd=completion.cost_usd,
                        created_at_monotonic=time.monotonic(),
                        ttl_seconds=self.settings.default_cache_ttl_seconds,
                    ),
                    enabled=ctx.policy.cache_enabled,
                    bypass=req.cache_bypass,
                    temperature=req.temperature,
                    response_schema=req.response_schema,
                    max_tokens=req.max_tokens,
                )

        with ctx.collector.span("pii_rehydrate") as attrs:
            final_content = self.firewall.rehydrate_output(
                completion.content,
                ctx.vault_map,
                ctx.pii_mode,
            )
            attrs["tokens_rehydrated"] = len(ctx.vault_map)

        failover_count = sum(1 for o in outcomes if not o.success)
        total_ms = ctx.collector.elapsed_ms
        await self._record_log_and_spend(
            trace_id=ctx.trace_id,
            tenant_id=ctx.tenant.id,
            key_id=ctx.vkey.id,
            policy_slug=ctx.policy.slug,
            model_requested=req.model,
            provider_used=completion.provider.value,
            model_used=completion.model,
            status_code=200,
            stream=False,
            cache_tier=cache_tier,
            prompt_tokens=completion.prompt_tokens,
            completion_tokens=completion.completion_tokens,
            cost_usd=completion.cost_usd,
            saved_cost_usd=0.0,
            ttft_ms=completion.ttft_ms,
            total_latency_ms=total_ms,
            failover_count=failover_count,
            pii_redactions=ctx.pii_redactions,
            guardrail_action=ctx.guardrail_action,
            guardrail_reason=effective_reason,
            prompt_preview=ctx.prompt_preview,
            response_preview=final_content,
            spans=ctx.collector.spans,
        )

        result = GatewayExecutionResult(
            trace_id=ctx.trace_id,
            completion_id=ctx.completion_id,
            created=ctx.created,
            provider=completion.provider,
            model=completion.model,
            content=final_content,
            finish_reason=completion.finish_reason,
            prompt_tokens=completion.prompt_tokens,
            completion_tokens=completion.completion_tokens,
            cost_usd=completion.cost_usd,
            ttft_ms=completion.ttft_ms,
            total_latency_ms=total_ms,
            cache_tier=cache_tier,
            failover_count=failover_count,
            pii_redactions=ctx.pii_redactions,
            guardrail_action=ctx.guardrail_action,
            guardrail_reason=effective_reason,
            spans=ctx.collector.spans,
        )
        headers = self.build_telemetry_headers(
            trace_id=ctx.trace_id,
            provider=completion.provider.value,
            cache_tier=cache_tier,
            ttft_ms=completion.ttft_ms,
            failover_count=failover_count,
            pii_redactions=ctx.pii_redactions,
            cost_usd=completion.cost_usd,
        )
        return result, headers

    async def prepare_stream(
        self,
        payload: ChatCompletionRequest,
        raw_api_key: str,
        *,
        policy_header: str | None = None,
        cache_bypass_header: bool = False,
    ) -> StreamSession:
        """Prepare an OpenAI-compatible SSE stream session with headers and chunk generator."""
        ctx = await self._prepare(
            payload,
            raw_api_key,
            policy_header=policy_header,
            cache_bypass_header=cache_bypass_header,
        )
        req = ctx.internal_req

        with ctx.collector.span("cache_lookup") as attrs:
            cache_tier, cached, similarity = self.cache.lookup(
                tenant_id=ctx.tenant.id,
                policy_slug=ctx.policy.slug,
                model=req.model,
                messages=req.messages,
                enabled=ctx.policy.cache_enabled,
                bypass=req.cache_bypass,
                temperature=req.temperature,
                semantic_threshold=ctx.policy.semantic_threshold,
                response_schema=req.response_schema,
                max_tokens=req.max_tokens,
            )
            attrs["tier"] = cache_tier.value
            attrs["similarity"] = round(similarity, 4)

        def _sse_frame(
            model: str,
            *,
            role: str | None = None,
            content: str | None = None,
            finish_reason: str | None = None,
        ) -> str:
            chunk = ChatCompletionStreamChunk(
                id=ctx.completion_id,
                created=ctx.created,
                model=model,
                choices=[
                    ChatCompletionStreamChoice(
                        index=0,
                        delta=ChatDeltaMessage(role=role, content=content),
                        finish_reason=finish_reason,
                    )
                ],
            )
            return f"data: {json.dumps(chunk.model_dump(exclude_none=True))}\n\n"

        if cached is not None and cache_tier in (CacheHitTier.L1_EXACT, CacheHitTier.L2_SEMANTIC):
            final_text = self.firewall.rehydrate_output(
                cached.content,
                ctx.vault_map,
                ctx.pii_mode,
            )
            ttft_ms = ctx.collector.elapsed_ms
            headers = self.build_telemetry_headers(
                trace_id=ctx.trace_id,
                provider=cached.provider,
                cache_tier=cache_tier,
                ttft_ms=ttft_ms,
                failover_count=0,
                pii_redactions=ctx.pii_redactions,
                cost_usd=0.0,
            )

            async def _cached_stream() -> AsyncIterator[str]:
                completed = False
                try:
                    yield _sse_frame(cached.model, role="assistant")
                    words = final_text.split(" ")
                    for i, word in enumerate(words):
                        token = word if i == 0 else f" {word}"
                        yield _sse_frame(cached.model, content=token)
                    yield _sse_frame(cached.model, finish_reason="stop")
                    yield "data: [DONE]\n\n"
                    completed = True
                finally:
                    with contextlib.suppress(Exception):
                        await asyncio.shield(
                            self._record_log_and_spend(
                                trace_id=ctx.trace_id,
                                tenant_id=ctx.tenant.id,
                                key_id=ctx.vkey.id,
                                policy_slug=ctx.policy.slug,
                                model_requested=req.model,
                                provider_used=cached.provider,
                                model_used=cached.model,
                                status_code=200 if completed else 499,
                                stream=True,
                                cache_tier=cache_tier,
                                prompt_tokens=cached.prompt_tokens,
                                completion_tokens=cached.completion_tokens,
                                cost_usd=0.0,
                                saved_cost_usd=cached.cost_usd,
                                ttft_ms=ttft_ms,
                                total_latency_ms=ctx.collector.elapsed_ms,
                                failover_count=0,
                                pii_redactions=ctx.pii_redactions,
                                guardrail_action=ctx.guardrail_action,
                                guardrail_reason=(
                                    ctx.guardrail_reason
                                    if completed
                                    else "Client disconnected mid-stream"
                                ),
                                prompt_preview=ctx.prompt_preview,
                                response_preview=final_text,
                                spans=ctx.collector.spans,
                            )
                        )

            return StreamSession(trace_id=ctx.trace_id, headers=headers, chunks=_cached_stream())

        base_offset = ctx.collector.elapsed_ms
        try:
            provider, used_model, delta_iter, outcomes, attempt_spans = (
                await self.executor.execute_stream(req, ctx.candidates)
            )
        except ProviderClientError as exc:
            await self._record_log_and_spend(
                trace_id=ctx.trace_id,
                tenant_id=ctx.tenant.id,
                key_id=ctx.vkey.id,
                policy_slug=ctx.policy.slug,
                model_requested=req.model,
                provider_used=exc.provider,
                model_used=req.model,
                status_code=exc.status_code,
                stream=True,
                cache_tier=cache_tier,
                prompt_tokens=estimate_messages_tokens(req.messages),
                completion_tokens=0,
                cost_usd=0.0,
                saved_cost_usd=0.0,
                ttft_ms=ctx.collector.elapsed_ms,
                total_latency_ms=ctx.collector.elapsed_ms,
                failover_count=0,
                pii_redactions=ctx.pii_redactions,
                guardrail_action=ctx.guardrail_action,
                guardrail_reason=exc.message,
                prompt_preview=ctx.prompt_preview,
                response_preview="",
                spans=ctx.collector.spans,
            )
            raise GatewayError(exc.status_code, "upstream_client_error", exc.message) from exc
        except ProviderTransientError as exc:
            await self._record_log_and_spend(
                trace_id=ctx.trace_id,
                tenant_id=ctx.tenant.id,
                key_id=ctx.vkey.id,
                policy_slug=ctx.policy.slug,
                model_requested=req.model,
                provider_used=exc.provider,
                model_used=req.model,
                status_code=503,
                stream=True,
                cache_tier=cache_tier,
                prompt_tokens=estimate_messages_tokens(req.messages),
                completion_tokens=0,
                cost_usd=0.0,
                saved_cost_usd=0.0,
                ttft_ms=ctx.collector.elapsed_ms,
                total_latency_ms=ctx.collector.elapsed_ms,
                failover_count=max(0, len(ctx.candidates) - 1),
                pii_redactions=ctx.pii_redactions,
                guardrail_action=ctx.guardrail_action,
                guardrail_reason=exc.message,
                prompt_preview=ctx.prompt_preview,
                response_preview="",
                spans=ctx.collector.spans,
            )
            raise GatewayError(503, "upstream_unavailable", exc.message) from exc

        for span in attempt_spans:
            ctx.collector.add_span(
                SpanEvent(
                    name=span.name,
                    start_offset_ms=base_offset + span.start_offset_ms,
                    duration_ms=span.duration_ms,
                    status=span.status,
                    attributes=span.attributes,
                )
            )

        ttft_ms = ctx.collector.elapsed_ms
        failover_count = sum(1 for o in outcomes if not o.success)
        headers = self.build_telemetry_headers(
            trace_id=ctx.trace_id,
            provider=provider.value,
            cache_tier=cache_tier,
            ttft_ms=ttft_ms,
            failover_count=failover_count,
            pii_redactions=ctx.pii_redactions,
            cost_usd=0.0,
        )

        async def _live_stream() -> AsyncIterator[str]:
            rehydrator = self.firewall.create_stream_rehydrator(ctx.vault_map, ctx.pii_mode)
            raw_parts: list[str] = []
            emitted_parts: list[str] = []
            prompt_tokens = estimate_messages_tokens(req.messages)
            completion_tokens = 0

            try:
                yield _sse_frame(used_model, role="assistant")
                async for delta in delta_iter:
                    if delta.delta_text:
                        raw_parts.append(delta.delta_text)
                        safe_out = rehydrator.feed(delta.delta_text)
                        if safe_out:
                            emitted_parts.append(safe_out)
                            yield _sse_frame(used_model, content=safe_out)
                    if delta.prompt_tokens > 0:
                        prompt_tokens = delta.prompt_tokens
                    if delta.completion_tokens > 0:
                        completion_tokens = delta.completion_tokens

                tail = rehydrator.flush()
                if tail:
                    emitted_parts.append(tail)
                    yield _sse_frame(used_model, content=tail)

                yield _sse_frame(used_model, finish_reason="stop")
                yield "data: [DONE]\n\n"
            except ProviderTransientError as exc:
                self.circuit_registry.record_failure(provider)
                raw_partial = "".join(raw_parts)
                emitted_partial = "".join(emitted_parts)
                if completion_tokens == 0:
                    completion_tokens = estimate_tokens(raw_partial)
                cost_usd = calculate_cost_usd(used_model, prompt_tokens, completion_tokens)
                await self._record_log_and_spend(
                    trace_id=ctx.trace_id,
                    tenant_id=ctx.tenant.id,
                    key_id=ctx.vkey.id,
                    policy_slug=ctx.policy.slug,
                    model_requested=req.model,
                    provider_used=provider.value,
                    model_used=used_model,
                    status_code=exc.status_code,
                    stream=True,
                    cache_tier=cache_tier,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cost_usd=cost_usd,
                    saved_cost_usd=0.0,
                    ttft_ms=ttft_ms,
                    total_latency_ms=ctx.collector.elapsed_ms,
                    failover_count=failover_count,
                    pii_redactions=ctx.pii_redactions,
                    guardrail_action=ctx.guardrail_action,
                    guardrail_reason=exc.message,
                    prompt_preview=ctx.prompt_preview,
                    response_preview=emitted_partial,
                    spans=ctx.collector.spans,
                )
                raise
            except (asyncio.CancelledError, GeneratorExit):
                raw_partial = "".join(raw_parts)
                emitted_partial = "".join(emitted_parts)
                if raw_partial or prompt_tokens > 0:
                    if completion_tokens == 0:
                        completion_tokens = estimate_tokens(raw_partial)
                    cost_usd = calculate_cost_usd(used_model, prompt_tokens, completion_tokens)
                    with contextlib.suppress(Exception):
                        await asyncio.shield(
                            self._record_log_and_spend(
                                trace_id=ctx.trace_id,
                                tenant_id=ctx.tenant.id,
                                key_id=ctx.vkey.id,
                                policy_slug=ctx.policy.slug,
                                model_requested=req.model,
                                provider_used=provider.value,
                                model_used=used_model,
                                status_code=499,
                                stream=True,
                                cache_tier=cache_tier,
                                prompt_tokens=prompt_tokens,
                                completion_tokens=completion_tokens,
                                cost_usd=cost_usd,
                                saved_cost_usd=0.0,
                                ttft_ms=ttft_ms,
                                total_latency_ms=ctx.collector.elapsed_ms,
                                failover_count=failover_count,
                                pii_redactions=ctx.pii_redactions,
                                guardrail_action=ctx.guardrail_action,
                                guardrail_reason="Client disconnected mid-stream",
                                prompt_preview=ctx.prompt_preview,
                                response_preview=emitted_partial,
                                spans=ctx.collector.spans,
                            )
                        )
                raise
            finally:
                aclose = getattr(delta_iter, "aclose", None)
                if callable(aclose):
                    with contextlib.suppress(Exception):
                        await aclose()

            raw_full = "".join(raw_parts)
            emitted_full = "".join(emitted_parts)
            if completion_tokens == 0:
                completion_tokens = estimate_tokens(raw_full)
            cost_usd = calculate_cost_usd(used_model, prompt_tokens, completion_tokens)

            with ctx.collector.span("guardrail_outbound") as attrs:
                out_findings = self.firewall.validate_output(
                    raw_full,
                    response_schema=req.response_schema,
                )
                attrs["findings"] = len(out_findings)

            stream_reason = ctx.guardrail_reason
            if out_findings:
                rules = ", ".join(sorted({f.rule for f in out_findings}))
                note = f"Outbound guardrail findings ({rules}); response not cached."
                stream_reason = f"{stream_reason}; {note}" if stream_reason else note

            if not out_findings:
                self.cache.store(
                    tenant_id=ctx.tenant.id,
                    policy_slug=ctx.policy.slug,
                    model=req.model,
                    messages=req.messages,
                    payload=CachedPayload(
                        content=raw_full,
                        provider=provider,
                        model=used_model,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        cost_usd=cost_usd,
                        created_at_monotonic=time.monotonic(),
                        ttl_seconds=self.settings.default_cache_ttl_seconds,
                    ),
                    enabled=ctx.policy.cache_enabled,
                    bypass=req.cache_bypass,
                    temperature=req.temperature,
                    response_schema=req.response_schema,
                    max_tokens=req.max_tokens,
                )

            await self._record_log_and_spend(
                trace_id=ctx.trace_id,
                tenant_id=ctx.tenant.id,
                key_id=ctx.vkey.id,
                policy_slug=ctx.policy.slug,
                model_requested=req.model,
                provider_used=provider.value,
                model_used=used_model,
                status_code=200,
                stream=True,
                cache_tier=cache_tier,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                saved_cost_usd=0.0,
                ttft_ms=ttft_ms,
                total_latency_ms=ctx.collector.elapsed_ms,
                failover_count=failover_count,
                pii_redactions=ctx.pii_redactions,
                guardrail_action=ctx.guardrail_action,
                guardrail_reason=stream_reason,
                prompt_preview=ctx.prompt_preview,
                response_preview=emitted_full,
                spans=ctx.collector.spans,
            )

        return StreamSession(trace_id=ctx.trace_id, headers=headers, chunks=_live_stream())
