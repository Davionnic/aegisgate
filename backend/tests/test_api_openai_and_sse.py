"""Integration tests for OpenAI-compatible /v1/chat/completions JSON and SSE streaming."""

from __future__ import annotations

import json

import httpx
import pytest

from aegisgate.seed import DEMO_API_KEY


@pytest.mark.asyncio
async def test_models_and_json_chat_completion(async_client: httpx.AsyncClient) -> None:
    models_resp = await async_client.get("/v1/models")
    assert models_resp.status_code == 200
    assert any(m["id"] == "aegis-balanced" for m in models_resp.json()["data"])

    resp = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {DEMO_API_KEY}"},
        json={
            "model": "aegis-balanced",
            "messages": [{"role": "user", "content": "Explain edge gateway observability."}],
            "stream": False,
        },
    )
    assert resp.status_code == 200
    assert resp.headers["X-Aegis-Trace-Id"].startswith("tr_")
    body = resp.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["role"] == "assistant"
    assert len(body["choices"][0]["message"]["content"]) > 10


@pytest.mark.asyncio
async def test_sse_streaming_with_pii_rehydration_and_cache(
    async_client: httpx.AsyncClient,
) -> None:
    payload = {
        "model": "aegis-balanced",
        "messages": [
            {
                "role": "user",
                "content": "Contact engineer ops@aegisgate.dev regarding latency alerts.",
            }
        ],
        "stream": True,
    }
    async with async_client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {DEMO_API_KEY}"},
        json=payload,
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        assert int(resp.headers["X-Aegis-PII-Redacted"]) >= 1
        chunks: list[str] = []
        done_seen = False
        async for line in resp.aiter_lines():
            if not line.startswith("data: "):
                continue
            data = line[6:]
            if data == "[DONE]":
                done_seen = True
                break
            parsed = json.loads(data)
            delta = parsed["choices"][0]["delta"]
            if delta.get("content"):
                chunks.append(delta["content"])
        assert done_seen
        full_text = "".join(chunks)
        assert "ops@aegisgate.dev" in full_text


@pytest.mark.asyncio
async def test_invalid_api_key_returns_401(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer ag_live_invalid_key"},
        json={"model": "aegis-balanced", "messages": [{"role": "user", "content": "Hello"}]},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_api_key"


@pytest.mark.asyncio
async def test_upstream_4xx_returns_structured_json_error(
    async_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aegisgate.domain.types import ProviderClientError
    from aegisgate.routing.executor import FailoverExecutor

    async def _raise_400(self, *args, **kwargs):
        raise ProviderClientError(400, "groq", "Upstream groq rejected request (HTTP 400)")

    monkeypatch.setattr(FailoverExecutor, "execute_complete", _raise_400)
    resp = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {DEMO_API_KEY}"},
        json={
            "model": "aegis-balanced",
            "messages": [{"role": "user", "content": "Trigger upstream 400 error."}],
            "aegis_cache_bypass": True,
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "upstream_client_error"


def test_openai_compat_build_payload_response_format_modes() -> None:
    from aegisgate.domain.enums import ProviderName
    from aegisgate.domain.types import ChatTurn, InternalChatRequest
    from aegisgate.providers.openai_compat_http import OpenAICompatHTTPProvider

    provider = OpenAICompatHTTPProvider(
        provider_name=ProviderName.OPENAI,
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
    )
    common = {
        "trace_id": "tr_1",
        "tenant_id": "ten_1",
        "key_id": "key_1",
        "policy_slug": "default",
        "messages": [ChatTurn(role="user", content="hi")],
        "model": "gpt-4o-mini",
    }
    req_obj = InternalChatRequest(**common, response_schema={"type": "json_object"})
    assert provider._build_payload(req_obj, "gpt-4o-mini", stream=False)["response_format"] == {
        "type": "json_object"
    }
    req_text = InternalChatRequest(**common, response_schema={"type": "text"})
    assert provider._build_payload(req_text, "gpt-4o-mini", stream=False)["response_format"] == {
        "type": "text"
    }
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    req_schema = InternalChatRequest(**common, response_schema=schema)
    assert provider._build_payload(req_schema, "gpt-4o-mini", stream=False)["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "aegisgate_response", "schema": schema},
    }


@pytest.mark.asyncio
async def test_gemini_http_provider_uses_header_and_does_not_leak_key_in_errors() -> None:
    from aegisgate.domain.types import ChatTurn, InternalChatRequest, ProviderTransientError
    from aegisgate.providers.gemini_http import GeminiHTTPProvider

    secret = "gemini-secret-key-999"
    seen_requests: list[httpx.Request] = []

    def _fail_transport(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        raise httpx.ConnectError(f"failed connecting to {request.url}", request=request)

    provider = GeminiHTTPProvider(api_key=secret, default_model="gemini-2.0-flash")
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(_fail_transport))
    req = InternalChatRequest(
        trace_id="tr_gem",
        tenant_id="t1",
        key_id="k1",
        policy_slug="default",
        model="gemini-2.0-flash",
        messages=[ChatTurn(role="user", content="hi")],
    )
    try:
        with pytest.raises(ProviderTransientError) as exc1:
            await provider.complete(req)
        assert secret not in exc1.value.message
        with pytest.raises(ProviderTransientError) as exc2:
            async for _ in provider.stream(req):
                pass
        assert secret not in exc2.value.message
        assert len(seen_requests) == 2
        for seen in seen_requests:
            assert seen.headers.get("x-goog-api-key") == secret
            assert secret not in str(seen.url)
    finally:
        await provider.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("factory", ["openai", "anthropic", "gemini"])
async def test_http_providers_wrap_malformed_200_as_transient_error(factory: str) -> None:
    from typing import Any

    import httpx

    from aegisgate.domain.enums import ProviderName
    from aegisgate.domain.types import ChatTurn, InternalChatRequest, ProviderTransientError
    from aegisgate.providers.anthropic_http import AnthropicHTTPProvider
    from aegisgate.providers.gemini_http import GeminiHTTPProvider
    from aegisgate.providers.openai_compat_http import OpenAICompatHTTPProvider

    def _html_200(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>bad gateway</html>", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(_html_200))
    if factory == "openai":
        provider: Any = OpenAICompatHTTPProvider(
            ProviderName.OPENAI, "https://example.invalid/v1", "gpt-4o-mini", "k", client=client
        )
    elif factory == "anthropic":
        provider = AnthropicHTTPProvider(api_key="k", client=client)
    else:
        provider = GeminiHTTPProvider(api_key="k", client=client)

    req = InternalChatRequest(
        trace_id="tr_bad200",
        tenant_id="t1",
        key_id="k1",
        policy_slug="default",
        model="auto",
        messages=[ChatTurn(role="user", content="hi")],
    )
    try:
        with pytest.raises(ProviderTransientError) as exc_info:
            await provider.complete(req)
        assert exc_info.value.status_code == 502
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("factory", ["openai", "anthropic", "gemini"])
async def test_http_providers_wrap_malformed_sse_and_preserve_zero_usage(factory: str) -> None:
    from typing import Any

    import httpx

    from aegisgate.domain.enums import ProviderName
    from aegisgate.domain.types import ChatTurn, InternalChatRequest, ProviderTransientError
    from aegisgate.providers.anthropic_http import AnthropicHTTPProvider
    from aegisgate.providers.gemini_http import GeminiHTTPProvider
    from aegisgate.providers.openai_compat_http import OpenAICompatHTTPProvider

    def _bad_sse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="data: null\n\n",
            headers={"content-type": "text/event-stream"},
            request=request,
        )

    def _zero_usage(request: httpx.Request) -> httpx.Response:
        if factory == "openai":
            body: dict[str, Any] = {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            }
        elif factory == "anthropic":
            body = {
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }
        else:
            body = {
                "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 0, "candidatesTokenCount": 0},
            }
        return httpx.Response(200, json=body, request=request)

    req = InternalChatRequest(
        trace_id="tr_sse_zero",
        tenant_id="t1",
        key_id="k1",
        policy_slug="default",
        model="auto",
        messages=[ChatTurn(role="user", content="hi")],
    )
    for handler, expect_err in ((_bad_sse, True), (_zero_usage, False)):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        if factory == "openai":
            provider: Any = OpenAICompatHTTPProvider(
                ProviderName.OPENAI, "https://example.invalid/v1", "gpt-4o-mini", "k", client=client
            )
        elif factory == "anthropic":
            provider = AnthropicHTTPProvider(api_key="k", client=client)
        else:
            provider = GeminiHTTPProvider(api_key="k", client=client)
        try:
            if expect_err:
                with pytest.raises(ProviderTransientError) as exc_info:
                    async for _ in provider.stream(req):
                        pass
                assert exc_info.value.status_code == 502
            else:
                res = await provider.complete(req)
                assert res.prompt_tokens == 0
                assert res.completion_tokens == 0
        finally:
            await client.aclose()
