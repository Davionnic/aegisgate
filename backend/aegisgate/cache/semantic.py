"""L2 namespace-isolated semantic cache backed by deterministic embeddings."""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from dataclasses import dataclass

from aegisgate.cache.embeddings import cosine_similarity, embed_text
from aegisgate.cache.exact import CachedPayload


@dataclass(slots=True)
class _SemanticEntry:
    namespace: str
    query_text: str
    embedding: list[float]
    payload: CachedPayload


class SemanticCache:
    """In-memory L2 semantic cache with tenant+policy+model namespace isolation."""

    def __init__(self, max_entries: int = 500, default_ttl_seconds: int = 3600) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self.max_entries = max_entries
        self.default_ttl_seconds = default_ttl_seconds
        self._entries: OrderedDict[str, _SemanticEntry] = OrderedDict()
        self._hits = 0
        self._misses = 0

    @staticmethod
    def _entry_key(namespace: str, query_text: str) -> str:
        digest = hashlib.sha256(query_text.strip().lower().encode("utf-8")).hexdigest()
        return f"{namespace}:{digest}"

    def lookup(
        self,
        namespace: str,
        query_text: str,
        threshold: float = 0.88,
        *,
        now: float | None = None,
    ) -> tuple[CachedPayload, float] | None:
        """Find the best non-expired semantic match in the given namespace."""
        query_vec = embed_text(query_text)
        if not any(query_vec):
            self._misses += 1
            return None

        current = time.monotonic() if now is None else now
        expired_keys: list[str] = []
        best_key: str | None = None
        best_payload: CachedPayload | None = None
        best_score = -1.0

        for key, entry in self._entries.items():
            if entry.payload.is_expired(now=current):
                expired_keys.append(key)
                continue
            if entry.namespace != namespace:
                continue
            score = cosine_similarity(query_vec, entry.embedding)
            if score > best_score:
                best_score = score
                best_key = key
                best_payload = entry.payload

        for key in expired_keys:
            self._entries.pop(key, None)

        if best_key is not None and best_payload is not None and best_score >= threshold:
            self._entries.move_to_end(best_key)
            self._hits += 1
            return best_payload, round(best_score, 4)

        self._misses += 1
        return None

    def store(
        self,
        namespace: str,
        query_text: str,
        payload: CachedPayload,
        ttl_seconds: int | None = None,
    ) -> None:
        """Store a semantic cache entry scoped to the provided namespace."""
        effective_ttl = payload.ttl_seconds if ttl_seconds is None else ttl_seconds
        if effective_ttl <= 0:
            return

        embedding = embed_text(query_text)
        if not any(embedding):
            return

        stored_payload = (
            payload
            if ttl_seconds is None
            else CachedPayload(
                content=payload.content,
                provider=payload.provider,
                model=payload.model,
                prompt_tokens=payload.prompt_tokens,
                completion_tokens=payload.completion_tokens,
                cost_usd=payload.cost_usd,
                created_at_monotonic=payload.created_at_monotonic,
                ttl_seconds=effective_ttl,
            )
        )
        key = self._entry_key(namespace, query_text)
        self._entries[key] = _SemanticEntry(
            namespace=namespace,
            query_text=query_text,
            embedding=embedding,
            payload=stored_payload,
        )
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        """Remove all semantic cache entries."""
        self._entries.clear()

    def stats(self) -> dict[str, int]:
        """Return entry count and hit/miss counters."""
        return {
            "entries": len(self._entries),
            "hits": self._hits,
            "misses": self._misses,
        }
