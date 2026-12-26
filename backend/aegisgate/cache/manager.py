"""Two-tier cache coordinator combining L1 exact and L2 semantic caches."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

from aegisgate.cache.exact import CachedPayload, ExactCache
from aegisgate.cache.semantic import SemanticCache
from aegisgate.domain.enums import CacheHitTier
from aegisgate.domain.types import ChatTurn


def _canonical_digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


class TwoTierCacheManager:
    """Coordinates L1 exact-match lookup followed by L2 semantic similarity lookup."""

    def __init__(
        self,
        exact_cache: ExactCache | None = None,
        semantic_cache: SemanticCache | None = None,
        default_ttl_seconds: int = 3600,
    ) -> None:
        self.default_ttl_seconds = default_ttl_seconds
        self.exact = exact_cache or ExactCache(default_ttl_seconds=default_ttl_seconds)
        self.semantic = semantic_cache or SemanticCache(default_ttl_seconds=default_ttl_seconds)

    @staticmethod
    def _semantic_target_index(messages: Sequence[ChatTurn]) -> int | None:
        for idx in range(len(messages) - 1, -1, -1):
            if messages[idx].role == "user" and messages[idx].content.strip():
                return idx
        return len(messages) - 1 if messages else None

    @classmethod
    def _build_namespace(
        cls,
        tenant_id: str,
        policy_slug: str,
        model: str,
        messages: Sequence[ChatTurn] | None = None,
        response_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        parts = [tenant_id, policy_slug, model]
        if response_schema is not None:
            parts.append(f"schema={_canonical_digest(response_schema)}")
        if max_tokens is not None:
            parts.append(f"max={max_tokens}")
        if messages:
            target_idx = cls._semantic_target_index(messages)
            context_turns = [
                {"role": turn.role, "content": turn.content}
                for idx, turn in enumerate(messages)
                if idx != target_idx
            ]
            if context_turns:
                parts.append(f"ctx={_canonical_digest(context_turns)}")
        return ":".join(parts)

    @classmethod
    def _extract_semantic_query(cls, messages: Sequence[ChatTurn]) -> str:
        target_idx = cls._semantic_target_index(messages)
        if target_idx is None:
            return ""
        return messages[target_idx].content

    def lookup(
        self,
        tenant_id: str,
        policy_slug: str,
        model: str,
        messages: Sequence[ChatTurn],
        *,
        enabled: bool = True,
        bypass: bool = False,
        temperature: float = 0.2,
        semantic_threshold: float = 0.88,
        response_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> tuple[CacheHitTier, CachedPayload | None, float]:
        """Attempt L1 exact lookup, falling back to L2 semantic lookup."""
        if not enabled or bypass or temperature > 0.5:
            return CacheHitTier.BYPASSED, None, 0.0

        exact_key = self.exact.build_key(
            tenant_id,
            policy_slug,
            model,
            messages,
            response_schema=response_schema,
            max_tokens=max_tokens,
        )
        exact_hit = self.exact.get(exact_key)
        if exact_hit is not None:
            return CacheHitTier.L1_EXACT, exact_hit, 1.0

        query_text = self._extract_semantic_query(messages)
        if query_text.strip():
            namespace = self._build_namespace(
                tenant_id,
                policy_slug,
                model,
                messages=messages,
                response_schema=response_schema,
                max_tokens=max_tokens,
            )
            semantic_hit = self.semantic.lookup(
                namespace,
                query_text,
                threshold=semantic_threshold,
            )
            if semantic_hit is not None:
                payload, score = semantic_hit
                return CacheHitTier.L2_SEMANTIC, payload, score

        return CacheHitTier.MISS, None, 0.0

    def store(
        self,
        tenant_id: str,
        policy_slug: str,
        model: str,
        messages: Sequence[ChatTurn],
        payload: CachedPayload,
        *,
        enabled: bool = True,
        bypass: bool = False,
        temperature: float = 0.2,
        ttl_seconds: int | None = None,
        response_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> None:
        """Populate both L1 exact and L2 semantic caches when cacheable."""
        if not enabled or bypass or temperature > 0.5:
            return

        effective_ttl = payload.ttl_seconds if ttl_seconds is None else ttl_seconds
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

        exact_key = self.exact.build_key(
            tenant_id,
            policy_slug,
            model,
            messages,
            response_schema=response_schema,
            max_tokens=max_tokens,
        )
        self.exact.put(exact_key, stored_payload)

        query_text = self._extract_semantic_query(messages)
        if query_text.strip():
            namespace = self._build_namespace(
                tenant_id,
                policy_slug,
                model,
                messages=messages,
                response_schema=response_schema,
                max_tokens=max_tokens,
            )
            self.semantic.store(namespace, query_text, stored_payload, ttl_seconds=effective_ttl)

    def flush(self) -> None:
        """Clear both L1 exact and L2 semantic caches."""
        self.exact.clear()
        self.semantic.clear()

    def stats(self) -> dict[str, int | float]:
        """Return combined L1 + L2 statistics matching CacheStatsRead."""
        l1 = self.exact.stats()
        l2 = self.semantic.stats()
        total_lookups = l1["hits"] + l1["misses"]
        combined_hits = l1["hits"] + l2["hits"]
        combined_hit_rate = round(combined_hits / total_lookups, 4) if total_lookups > 0 else 0.0
        return {
            "l1_entries": l1["entries"],
            "l1_hits": l1["hits"],
            "l1_misses": l1["misses"],
            "l2_entries": l2["entries"],
            "l2_hits": l2["hits"],
            "l2_misses": l2["misses"],
            "combined_hit_rate": combined_hit_rate,
        }
