"""Microsecond-resolution span waterfall collector for gateway request tracing."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from aegisgate.domain.types import SpanEvent


class SpanCollector:
    """Collects ordered execution spans relative to the request start timestamp."""

    def __init__(self) -> None:
        self._origin = time.perf_counter()
        self._spans: list[SpanEvent] = []

    @property
    def elapsed_ms(self) -> float:
        """Return total elapsed milliseconds since collector creation."""
        return (time.perf_counter() - self._origin) * 1000.0

    @property
    def spans(self) -> list[SpanEvent]:
        """Return collected span events in insertion order."""
        return list(self._spans)

    def add_span(self, span: SpanEvent) -> None:
        """Append a pre-built span event."""
        self._spans.append(span)

    def extend(self, spans: list[SpanEvent]) -> None:
        """Extend with child spans (e.g., provider failover attempt spans)."""
        self._spans.extend(spans)

    @contextmanager
    def span(
        self,
        name: str,
        attributes: dict[str, Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Time a synchronous or logical block and record its SpanEvent."""
        attrs: dict[str, Any] = dict(attributes or {})
        start = time.perf_counter()
        offset_ms = (start - self._origin) * 1000.0
        status = "ok"
        try:
            yield attrs
        except Exception as exc:
            status = "error"
            attrs["error"] = str(exc)
            raise
        finally:
            duration_ms = (time.perf_counter() - start) * 1000.0
            self._spans.append(
                SpanEvent(
                    name=name,
                    start_offset_ms=offset_ms,
                    duration_ms=duration_ms,
                    status=status,
                    attributes=attrs,
                )
            )
