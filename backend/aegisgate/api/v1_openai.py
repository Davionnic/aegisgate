"""OpenAI-compatible /v1/chat/completions (JSON + SSE) and /v1/models endpoints."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, Header, Response
from fastapi.responses import JSONResponse, StreamingResponse

from aegisgate.api.deps import extract_bearer_token, get_gateway
from aegisgate.core.gateway import GatewayError, GatewayService
from aegisgate.schemas.openai_compat import (
    ChatCompletionChoice,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessageSchema,
    ModelCard,
    ModelListResponse,
    UsageStats,
)

router = APIRouter(prefix="/v1", tags=["openai-compat"])


@router.get("/models", response_model=ModelListResponse)
async def list_models(gateway: GatewayService = Depends(get_gateway)) -> ModelListResponse:
    """Expose gateway policy aliases and configured upstream provider models."""
    now = int(time.time())
    cards = [
        ModelCard(id="aegis-balanced", created=now, owned_by="aegisgate"),
        ModelCard(id="aegis-auto", created=now, owned_by="aegisgate"),
    ]
    for name in gateway.provider_registry.list_provider_names():
        cards.append(
            ModelCard(
                id=gateway.provider_registry.default_model_for(name),
                created=now,
                owned_by=name.value,
            )
        )
    return ModelListResponse(data=cards)


@router.post("/chat/completions")
async def create_chat_completion(
    payload: ChatCompletionRequest,
    response: Response,
    api_key: str = Depends(extract_bearer_token),
    gateway: GatewayService = Depends(get_gateway),
    x_aegis_policy: str | None = Header(default=None),
    x_aegis_cache_bypass: str | None = Header(default=None),
) -> Any:
    """Drop-in OpenAI-compatible chat completions endpoint supporting JSON and SSE streaming."""
    bypass = (x_aegis_cache_bypass or "").strip().lower() in {"1", "true", "yes"}
    try:
        if payload.stream:
            stream_session = await gateway.prepare_stream(
                payload,
                api_key,
                policy_header=x_aegis_policy,
                cache_bypass_header=bypass,
            )
            return StreamingResponse(
                stream_session.chunks,
                media_type="text/event-stream",
                headers={
                    **stream_session.headers,
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                },
            )

        result, headers = await gateway.execute_chat(
            payload,
            api_key,
            policy_header=x_aegis_policy,
            cache_bypass_header=bypass,
        )
    except GatewayError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            headers=exc.headers,
            content={
                "error": {
                    "message": exc.message,
                    "type": exc.code,
                    "code": exc.code,
                }
            },
        )

    for key, value in headers.items():
        response.headers[key] = value

    return ChatCompletionResponse(
        id=result.completion_id,
        created=result.created,
        model=result.model,
        choices=[
            ChatCompletionChoice(
                index=0,
                message=ChatMessageSchema(role="assistant", content=result.content),
                finish_reason=result.finish_reason,
            )
        ],
        usage=UsageStats(
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.prompt_tokens + result.completion_tokens,
        ),
        aegis_meta={
            "trace_id": result.trace_id,
            "provider": result.provider.value,
            "cache_tier": result.cache_tier.value,
            "ttft_ms": round(result.ttft_ms, 2),
            "total_latency_ms": round(result.total_latency_ms, 2),
            "failover_count": result.failover_count,
            "pii_redactions": result.pii_redactions,
            "guardrail_action": result.guardrail_action.value,
            "cost_usd": round(result.cost_usd, 6),
        },
    )
