"""L1 exact-match LRU + TTL cache keyed by tenant, policy, model, and messages."""

from __future__ import annotations

import hashlib
import json
import time
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from aegisgate.domain.enums import ProviderName
from aegisgate.domain.types import ChatTurn


@dataclass(slots=True)
class CachedPayload:
    """Cached completion response and token/cost metadata."""

    content: str
    provider: ProviderName
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    created_at_monotonic: float = field(default_factory=time.monotonic)
    ttl_seconds: int = 3600

    def is_expired(self, now: float | None = None) -> bool:
        """Return True if this cache entry has exceeded its TTL."""
        if self.ttl_seconds <= 0:
            return True
        current = time.monotonic() if now is None else now
        return (current - self.created_at_monotonic) >= self.ttl_seconds


class ExactCache:
    """In-memory L1 exact cache with O(1) LRU eviction and TTL expiration."""

    def __init__(self, max_entries: int = 1000, default_ttl_seconds: int = 3600) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self.max_entries = max_entries
        self.default_ttl_seconds = default_ttl_seconds
        self._entries: OrderedDict[str, CachedPayload] = OrderedDict()
        self._hits = 0
        self._misses = 0

    @staticmethod
    def build_key(
        tenant_id: str,
        policy_slug: str,
        model: str,
        messages: Sequence[ChatTurn],
        response_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """Build a deterministic SHA-256 key scoped to tenant, policy, model, and limits."""
        canonical = {
            "tenant_id": tenant_id,
            "policy_slug": policy_slug,
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "response_schema": response_schema,
            "max_tokens": max_tokens,
        }
        raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get(self, key: str, *, now: float | None = None) -> CachedPayload | None:
        """Fetch an entry by exact key, enforcing TTL and updating LRU order."""
        payload = self._entries.get(key)
        if payload is None:
            self._misses += 1
            return None
        if payload.is_expired(now=now):
            del self._entries[key]
            self._misses += 1
            return None
        self._entries.move_to_end(key)
        self._hits += 1
        return payload

    def put(self, key: str, payload: CachedPayload) -> None:
        """Insert or refresh an entry and evict the least-recently-used item if full."""
        if payload.ttl_seconds <= 0:
            return
        self._entries[key] = payload
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        """Remove all cached entries."""
        self._entries.clear()

    def stats(self) -> dict[str, int]:
        """Return entry count and hit/miss counters."""
        return {
            "entries": len(self._entries),
            "hits": self._hits,
            "misses": self._misses,
        }
