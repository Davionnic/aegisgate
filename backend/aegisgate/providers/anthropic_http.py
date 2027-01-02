"""Anthropic Messages API (/v1/messages) HTTP provider adapter."""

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
    DEFAULT_MODEL_FOR_PROVIDER,
    calculate_cost_usd,
    estimate_messages_tokens,
    estimate_tokens,
)


class AnthropicHTTPProvider(BaseLLMProvider):
    """Live HTTP adapter for Anthropic /v1/messages JSON and SSE streaming."""

    def __init__(
        self,
        api_key: str,
        default_model: str = DEFAULT_MODEL_FOR_PROVIDER[ProviderName.ANTHROPIC],
        base_url: str = "https://api.anthropic.com",
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.provider_name = ProviderName.ANTHROPIC
        self.default_model = default_model
        self.is_live = True
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._owns_client = client is None
        self._client = (
            client
            if client is not None
            else httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds))
        )

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    def _build_payload(
        self,
        request: InternalChatRequest,
        model: str,
        *,
        stream: bool,
    ) -> dict[str, Any]:
        system_parts: list[str] = []
        messages: list[dict[str, str]] = []
        for turn in request.messages:
            if turn.role == "system":
                system_parts.append(turn.content)
            else:
                role = "assistant" if turn.role == "assistant" else "user"
                messages.append({"role": role, "content": turn.content})

        if not messages:
            messages.append({"role": "user", "content": ""})

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "messages": messages,
            "stream": stream,
        }
        if system_parts:
            payload["system"] = "\n".join(system_parts)
        return payload

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 429 or status >= 500:
            raise ProviderTransientError(
                status_code=status,
                provider=self.provider_name.value,
                message=f"Anthropic returned HTTP {status}",
            )
        if status >= 400:
            detail = response.text[:300]
            raise ProviderClientError(
                status_code=status,
                provider=self.provider_name.value,
                message=f"Anthropic rejected request (HTTP {status}): {detail}",
            )

    async def complete(
        self,
        request: InternalChatRequest,
        model: str | None = None,
    ) -> ProviderCompletion:
        resolved_model = model or self.default_model
        url = f"{self._base_url}/v1/messages"
        payload = self._build_payload(request, resolved_model, stream=False)
        start = time.perf_counter()

        try:
            response = await self._client.post(url, json=payload, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise ProviderTransientError(
                status_code=504,
                provider=self.provider_name.value,
                message=f"Timeout calling Anthropic: {exc}",
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderTransientError(
                status_code=503,
                provider=self.provider_name.value,
                message=f"Network error calling Anthropic: {exc}",
            ) from exc

        self._raise_for_status(response)
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("expected JSON object")
            content_blocks = data.get("content") or []
            text_parts = [
                str(block.get("text", ""))
                for block in content_blocks
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            content = "".join(text_parts)
            used_model = str(data.get("model") or resolved_model)
            stop_reason = str(data.get("stop_reason") or "stop")
            finish_reason = "stop" if stop_reason == "end_turn" else stop_reason

            usage = data.get("usage") or {}
            raw_pt = usage.get("input_tokens")
            raw_ct = usage.get("output_tokens")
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
        url = f"{self._base_url}/v1/messages"
        payload = self._build_payload(request, resolved_model, stream=True)
        prompt_tokens = estimate_messages_tokens(request.messages)
        completion_tokens = 0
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
                        message=f"Anthropic stream returned HTTP {response.status_code}",
                    )
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")[:300]
                    raise ProviderClientError(
                        status_code=response.status_code,
                        provider=self.provider_name.value,
                        message=(
                            f"Anthropic stream rejected "
                            f"(HTTP {response.status_code}): {body}"
                        ),
                    )

                async for line in response.aiter_lines():
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    raw_data = stripped[5:].strip()
                    try:
                        event: Any = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue

                    try:
                        if not isinstance(event, dict):
                            raise ValueError("expected JSON object")
                        event_type = event.get("type")
                        text: Any = None
                        if event_type == "message_start":
                            msg = event.get("message") or {}
                            if msg.get("model"):
                                used_model = str(msg["model"])
                            usage = msg.get("usage") or {}
                            if usage.get("input_tokens") is not None and not isinstance(
                                usage.get("input_tokens"), bool
                            ):
                                prompt_tokens = int(usage["input_tokens"])
                        elif event_type == "content_block_delta":
                            delta = event.get("delta") or {}
                            text = delta.get("text")
                        elif event_type == "message_delta":
                            delta = event.get("delta") or {}
                            stop_reason = delta.get("stop_reason")
                            if stop_reason:
                                finish_reason = (
                                    "stop" if stop_reason == "end_turn" else str(stop_reason)
                                )
                            usage = event.get("usage") or {}
                            if usage.get("output_tokens") is not None and not isinstance(
                                usage.get("output_tokens"), bool
                            ):
                                completion_tokens = int(usage["output_tokens"])
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                        raise ProviderTransientError(
                            status_code=502,
                            provider=self.provider_name.value,
                            message=(
                                f"Upstream {self.provider_name.value} sent malformed stream: {exc}"
                            ),
                        ) from exc

                    if event_type == "content_block_delta" and isinstance(text, str) and text:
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
                message=f"Timeout streaming from Anthropic: {exc}",
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderTransientError(
                status_code=503,
                provider=self.provider_name.value,
                message=f"Network error streaming from Anthropic: {exc}",
            ) from exc

        if completion_tokens == 0:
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
