"""Google Gemini generateContent / streamGenerateContent HTTP provider adapter."""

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


class GeminiHTTPProvider(BaseLLMProvider):
    """Live HTTP adapter for Gemini generateContent and streamGenerateContent."""

    def __init__(
        self,
        api_key: str,
        default_model: str = DEFAULT_MODEL_FOR_PROVIDER[ProviderName.GEMINI],
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.provider_name = ProviderName.GEMINI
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

    def _build_payload(self, request: InternalChatRequest) -> dict[str, Any]:
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        for turn in request.messages:
            if turn.role == "system":
                system_parts.append(turn.content)
            else:
                role = "model" if turn.role == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": turn.content}]})

        if not contents:
            contents.append({"role": "user", "parts": [{"text": ""}]})

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": request.temperature,
                "maxOutputTokens": request.max_tokens,
            },
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n".join(system_parts)}]}
        return payload

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 429 or status >= 500:
            raise ProviderTransientError(
                status_code=status,
                provider=self.provider_name.value,
                message=f"Gemini returned HTTP {status}",
            )
        if status >= 400:
            detail = response.text[:300]
            raise ProviderClientError(
                status_code=status,
                provider=self.provider_name.value,
                message=f"Gemini rejected request (HTTP {status}): {detail}",
            )

    @staticmethod
    def _extract_candidate_text(data: dict[str, Any]) -> tuple[str, str]:
        candidates = data.get("candidates") or []
        if not candidates:
            return "", "stop"
        first = candidates[0]
        content_obj = first.get("content") or {}
        parts = content_obj.get("parts") or []
        text = "".join(
            str(part.get("text", "")) for part in parts if isinstance(part, dict)
        )
        raw_reason = str(first.get("finishReason") or "STOP").lower()
        finish_reason = "stop" if raw_reason == "stop" else raw_reason
        return text, finish_reason

    async def complete(
        self,
        request: InternalChatRequest,
        model: str | None = None,
    ) -> ProviderCompletion:
        resolved_model = model or self.default_model
        url = f"{self._base_url}/models/{resolved_model}:generateContent"
        payload = self._build_payload(request)
        start = time.perf_counter()

        try:
            response = await self._client.post(
                url,
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": self._api_key,
                },
            )
        except httpx.TimeoutException as exc:
            raise ProviderTransientError(
                status_code=504,
                provider=self.provider_name.value,
                message=f"Timeout calling Gemini: {exc}",
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderTransientError(
                status_code=503,
                provider=self.provider_name.value,
                message=f"Network error calling Gemini: {exc}",
            ) from exc

        self._raise_for_status(response)
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("expected JSON object")
            content, finish_reason = self._extract_candidate_text(data)
            usage = data.get("usageMetadata") or {}
            raw_pt = usage.get("promptTokenCount")
            raw_ct = usage.get("candidatesTokenCount")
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
        cost_usd = calculate_cost_usd(resolved_model, prompt_tokens, completion_tokens)

        return ProviderCompletion(
            provider=self.provider_name,
            model=resolved_model,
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
        url = f"{self._base_url}/models/{resolved_model}:streamGenerateContent"
        payload = self._build_payload(request)
        prompt_tokens = estimate_messages_tokens(request.messages)
        completion_tokens = 0
        accumulated: list[str] = []
        finish_reason = "stop"

        try:
            async with self._client.stream(
                "POST",
                url,
                params={"alt": "sse"},
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": self._api_key,
                },
            ) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    await response.aread()
                    raise ProviderTransientError(
                        status_code=response.status_code,
                        provider=self.provider_name.value,
                        message=f"Gemini stream returned HTTP {response.status_code}",
                    )
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")[:300]
                    raise ProviderClientError(
                        status_code=response.status_code,
                        provider=self.provider_name.value,
                        message=(
                            f"Gemini stream rejected "
                            f"(HTTP {response.status_code}): {body}"
                        ),
                    )

                async for line in response.aiter_lines():
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    raw_data = stripped[5:].strip()
                    try:
                        chunk: Any = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue

                    try:
                        if not isinstance(chunk, dict):
                            raise ValueError("expected JSON object")
                        text, chunk_reason = self._extract_candidate_text(chunk)
                        if chunk_reason:
                            finish_reason = chunk_reason
                        usage = chunk.get("usageMetadata") or {}
                        if usage.get("promptTokenCount") is not None and not isinstance(
                            usage.get("promptTokenCount"), bool
                        ):
                            prompt_tokens = int(usage["promptTokenCount"])
                        if usage.get("candidatesTokenCount") is not None and not isinstance(
                            usage.get("candidatesTokenCount"), bool
                        ):
                            completion_tokens = int(usage["candidatesTokenCount"])
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                        raise ProviderTransientError(
                            status_code=502,
                            provider=self.provider_name.value,
                            message=(
                                f"Upstream {self.provider_name.value} sent malformed stream: {exc}"
                            ),
                        ) from exc

                    if text:
                        accumulated.append(text)
                        yield ProviderStreamDelta(
                            provider=self.provider_name,
                            model=resolved_model,
                            delta_text=text,
                            is_final=False,
                        )
        except httpx.TimeoutException as exc:
            raise ProviderTransientError(
                status_code=504,
                provider=self.provider_name.value,
                message=f"Timeout streaming from Gemini: {exc}",
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderTransientError(
                status_code=503,
                provider=self.provider_name.value,
                message=f"Network error streaming from Gemini: {exc}",
            ) from exc

        if completion_tokens == 0:
            completion_tokens = estimate_tokens("".join(accumulated))

        yield ProviderStreamDelta(
            provider=self.provider_name,
            model=resolved_model,
            delta_text="",
            is_final=True,
            finish_reason=finish_reason,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
