"""In-memory async pub/sub ring buffer feeding live SSE dashboard telemetry."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from typing import Any


class TelemetryEventBus:
    """Broadcasts compact trace events to live SSE subscribers."""

    def __init__(self, history_size: int = 50) -> None:
        self._history: deque[dict[str, Any]] = deque(maxlen=history_size)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def publish(self, event: dict[str, Any]) -> None:
        """Append event to ring buffer and fan out non-blockingly to active subscribers."""
        self._history.append(event)
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in self._subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

    def recent_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return most recent buffered telemetry events."""
        items = list(self._history)
        return items[-limit:]

    async def subscribe_queue(self) -> asyncio.Queue[dict[str, Any]]:
        """Register and return a raw event queue for long-lived subscribers."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._subscribers.add(queue)
        return queue

    def unsubscribe_queue(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Detach a previously registered subscriber queue."""
        self._subscribers.discard(queue)

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        """Yield live telemetry events as they arrive."""
        queue = await self.subscribe_queue()
        try:
            while True:
                event = await queue.get()
                yield event
        finally:
            self.unsubscribe_queue(queue)

    def clear(self) -> None:
        """Reset buffered history (used between isolated tests)."""
        self._history.clear()
