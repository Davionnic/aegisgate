"""OpenAI-compatible HTTP provider adapter for OpenAI, Groq, and Ollama."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from aegisgate.domain.enums import ProviderName
from aegisgate.domain.types import (
    InternalChatRequest,
    ProviderClientError,
    ProviderCompletion,
    ProviderStreamDelta,
    ProviderTransientError,
)
from aegisgate.providers.base import BaseLLMProvider
from aegisgate.providers.pricing import (
    calculate_cost_usd,
    estimate_messages_tokens,
    estimate_tokens,
)


class OpenAICompatHTTPProvider(BaseLLMProvider):
    """Live HTTP client for OpenAI-compatible /chat/completions endpoints."""

    def __init__(
        self,
        provider_name: ProviderName,
        base_url: str,
        default_model: str,
        api_key: str | None = None,
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.default_model = default_model
        self.is_live = True
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._owns_client = client is None
        self._client = (
            client
            if client is not None
            else httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds))
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _build_payload(
        self,
        request: InternalChatRequest,
        model: str,
        *,
        stream: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "stream": stream,
        }
        if request.response_schema is not None and not stream:
            if len(request.response_schema) == 1 and request.response_schema.get("type") in {
                "json_object",
                "text",
            }:
                payload["response_format"] = {"type": request.response_schema["type"]}
            else:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "aegisgate_response",
                        "schema": request.response_schema,
                    },
                }
        return payload

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 429 or status >= 500:
            raise ProviderTransientError(
                status_code=status,
                provider=self.provider_name.value,
                message=f"Upstream {self.provider_name.value} returned HTTP {status}",
            )
        if status >= 400:
            detail = response.text[:300]
            raise ProviderClientError(
                status_code=status,
                provider=self.provider_name.value,
                message=(
                    f"Upstream {self.provider_name.value} rejected request "
                    f"(HTTP {status}): {detail}"
                ),
            )

    async def complete(
        self,
        request: InternalChatRequest,
        model: str | None = None,
    ) -> ProviderCompletion:
        resolved_model = model or self.default_model
        url = f"{self._base_url}/chat/completions"
        payload = self._build_payload(request, resolved_model, stream=False)
        start = time.perf_counter()

        try:
            response = await self._client.post(url, json=payload, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise ProviderTransientError(
                status_code=504,
                provider=self.provider_name.value,
                message=f"Timeout calling {self.provider_name.value}: {exc}",
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderTransientError(
                status_code=503,
                provider=self.provider_name.value,
                message=f"Network error calling {self.provider_name.value}: {exc}",
            ) from exc

        self._raise_for_status(response)
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("expected JSON object")
            choices = data.get("choices") or []
            first_choice = choices[0] if choices else {}
            message = first_choice.get("message") or {}
            content = str(message.get("content") or "")
            finish_reason = str(first_choice.get("finish_reason") or "stop")
            used_model = str(data.get("model") or resolved_model)

            usage = data.get("usage") or {}
            raw_pt = usage.get("prompt_tokens")
            raw_ct = usage.get("completion_tokens")
            prompt_tokens = (
                int(raw_pt)
                if raw_pt is not None and not isinstance(raw_pt, bool)
                else estimate_messages_tokens(request.messages)
            )
            completion_tokens = (
                int(raw_ct)
                if raw_ct is not None and not isinstance(raw_ct, bool)
                else estimate_tokens(content)
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderTransientError(
                status_code=502,
                provider=self.provider_name.value,
                message=f"Upstream {self.provider_name.value} returned malformed response: {exc}",
            ) from exc
        total_latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
        cost_usd = calculate_cost_usd(used_model, prompt_tokens, completion_tokens)

        return ProviderCompletion(
            provider=self.provider_name,
            model=used_model,
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            ttft_ms=total_latency_ms,
            total_latency_ms=total_latency_ms,
            finish_reason=finish_reason,
            cost_usd=cost_usd,
        )

    async def stream(
        self,
        request: InternalChatRequest,
        model: str | None = None,
    ) -> AsyncIterator[ProviderStreamDelta]:
        resolved_model = model or self.default_model
        url = f"{self._base_url}/chat/completions"
        payload = self._build_payload(request, resolved_model, stream=True)
        prompt_tokens = estimate_messages_tokens(request.messages)
        accumulated: list[str] = []
        finish_reason = "stop"
        used_model = resolved_model

        try:
            async with self._client.stream(
                "POST",
                url,
                json=payload,
                headers=self._headers(),
            ) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    await response.aread()
                    raise ProviderTransientError(
                        status_code=response.status_code,
                        provider=self.provider_name.value,
                        message=(
                            f"Upstream {self.provider_name.value} stream returned "
                            f"HTTP {response.status_code}"
                        ),
                    )
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")[:300]
                    raise ProviderClientError(
                        status_code=response.status_code,
                        provider=self.provider_name.value,
                        message=(
                            f"Upstream {self.provider_name.value} stream rejected "
                            f"(HTTP {response.status_code}): {body}"
                        ),
                    )

                async for line in response.aiter_lines():
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    raw_data = stripped[5:].strip()
                    if raw_data == "[DONE]":
                        break
                    try:
                        chunk: Any = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue

                    try:
                        if not isinstance(chunk, dict):
                            raise ValueError("expected JSON object")
                        if chunk.get("model"):
                            used_model = str(chunk["model"])
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0]
                        if not isinstance(choice, dict):
                            raise ValueError("expected choice object")
                        delta = choice.get("delta") or {}
                        text = delta.get("content")
                        if choice.get("finish_reason"):
                            finish_reason = str(choice["finish_reason"])
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                        raise ProviderTransientError(
                            status_code=502,
                            provider=self.provider_name.value,
                            message=(
                                f"Upstream {self.provider_name.value} sent malformed stream: {exc}"
                            ),
                        ) from exc
                    if isinstance(text, str) and text:
                        accumulated.append(text)
                        yield ProviderStreamDelta(
                            provider=self.provider_name,
                            model=used_model,
                            delta_text=text,
                            is_final=False,
                        )
        except httpx.TimeoutException as exc:
            raise ProviderTransientError(
                status_code=504,
                provider=self.provider_name.value,
                message=f"Timeout streaming from {self.provider_name.value}: {exc}",
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderTransientError(
                status_code=503,
                provider=self.provider_name.value,
                message=f"Network error streaming from {self.provider_name.value}: {exc}",
            ) from exc

        completion_tokens = estimate_tokens("".join(accumulated))
        yield ProviderStreamDelta(
            provider=self.provider_name,
            model=used_model,
            delta_text="",
            is_final=True,
            finish_reason=finish_reason,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
