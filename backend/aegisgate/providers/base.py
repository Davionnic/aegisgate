"""Abstract base interface for all upstream LLM providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from aegisgate.domain.enums import ProviderName
from aegisgate.domain.types import (
    InternalChatRequest,
    ProviderCompletion,
    ProviderStreamDelta,
)


class BaseLLMProvider(ABC):
    """Contract implemented by live HTTP adapters and local chaos-enabled mocks."""

    provider_name: ProviderName
    default_model: str
    is_live: bool

    @abstractmethod
    async def complete(
        self,
        request: InternalChatRequest,
        model: str | None = None,
    ) -> ProviderCompletion:
        """Execute a non-streaming chat completion request."""

    @abstractmethod
    def stream(
        self,
        request: InternalChatRequest,
        model: str | None = None,
    ) -> AsyncIterator[ProviderStreamDelta]:
        """Execute a streaming chat completion request yielding token deltas."""

    async def aclose(self) -> None:
        """Release any underlying network resources."""
        return None
