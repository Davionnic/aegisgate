"""Tests for upstream stream cleanup and mid-stream failure handling."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from aegisgate.domain.enums import ProviderName
from aegisgate.domain.types import (
    ChatTurn,
    InternalChatRequest,
    ProviderStreamDelta,
    ProviderTransientError,
)
from aegisgate.routing.circuit_breaker import CircuitBreakerRegistry
from aegisgate.routing.executor import FailoverExecutor
from aegisgate.routing.selector import SmartRouter


class _FakeStreamAdapter:
    def __init__(self, fail_mid_stream: bool) -> None:
        self.fail_mid_stream = fail_mid_stream
        self.closed = False

    def stream(
        self, request: InternalChatRequest, model: str
    ) -> AsyncIterator[ProviderStreamDelta]:
        adapter = self

        async def _gen() -> AsyncIterator[ProviderStreamDelta]:
            try:
                yield ProviderStreamDelta(provider=ProviderName.MOCK, model=model, delta_text="hi ")
                if adapter.fail_mid_stream:
                    raise ProviderTransientError(503, "mock", "boom mid-stream")
                yield ProviderStreamDelta(provider=ProviderName.MOCK, model=model, delta_text="bye")
            finally:
                adapter.closed = True

        return _gen()


class _FakeRegistry:
    def __init__(self, adapter: _FakeStreamAdapter) -> None:
        self._adapter = adapter

    def get_provider(self, _name: ProviderName) -> _FakeStreamAdapter:
        return self._adapter

    def default_model_for(self, _name: ProviderName) -> str:
        return "mock-v1"


@pytest.mark.asyncio
async def test_chain_stream_closes_tail_on_mid_stream_error_and_early_close() -> None:
    req = InternalChatRequest(
        trace_id="tr_stream_close",
        tenant_id="t1",
        key_id="k1",
        policy_slug="balanced-prod",
        model="auto",
        messages=[ChatTurn(role="user", content="hello")],
        stream=True,
    )
    failing_adapter = _FakeStreamAdapter(fail_mid_stream=True)
    executor = FailoverExecutor(
        _FakeRegistry(failing_adapter),  # type: ignore[arg-type]
        CircuitBreakerRegistry(),
        SmartRouter(),
    )
    _, _, stream, _, _ = await executor.execute_stream(req, [ProviderName.MOCK])
    assert (await anext(stream)).delta_text == "hi "
    with pytest.raises(ProviderTransientError, match="boom mid-stream"):
        await anext(stream)
    await stream.aclose()
    assert failing_adapter.closed is True

    early_adapter = _FakeStreamAdapter(fail_mid_stream=False)
    executor2 = FailoverExecutor(
        _FakeRegistry(early_adapter),  # type: ignore[arg-type]
        CircuitBreakerRegistry(),
        SmartRouter(),
    )
    _, _, stream2, _, _ = await executor2.execute_stream(req, [ProviderName.MOCK])
    assert (await anext(stream2)).delta_text == "hi "
    await stream2.aclose()
    assert early_adapter.closed is True
