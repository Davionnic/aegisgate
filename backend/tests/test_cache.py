"""Unit tests for L1 exact cache, deterministic embeddings, L2 semantic cache, and manager."""

from __future__ import annotations

import math
import time

from aegisgate.cache import (
    EMBEDDING_DIM,
    CachedPayload,
    ExactCache,
    SemanticCache,
    TwoTierCacheManager,
    cosine_similarity,
    embed_text,
)
from aegisgate.domain.enums import CacheHitTier, ProviderName
from aegisgate.domain.types import ChatTurn


def _make_payload(content: str = "Cached response", ttl_seconds: int = 3600) -> CachedPayload:
    return CachedPayload(
        content=content,
        provider=ProviderName.MOCK,
        model="gpt-4o-mini",
        prompt_tokens=20,
        completion_tokens=40,
        cost_usd=0.0005,
        created_at_monotonic=time.monotonic(),
        ttl_seconds=ttl_seconds,
    )


def test_exact_cache_lru_eviction_and_ttl() -> None:
    cache = ExactCache(max_entries=2, default_ttl_seconds=60)
    k1 = cache.build_key("t1", "prod", "m1", [ChatTurn(role="user", content="first")])
    k2 = cache.build_key("t1", "prod", "m1", [ChatTurn(role="user", content="second")])
    k3 = cache.build_key("t1", "prod", "m1", [ChatTurn(role="user", content="third")])

    cache.put(k1, _make_payload("one"))
    cache.put(k2, _make_payload("two"))

    # Touch k1 so k2 becomes least-recently-used.
    assert cache.get(k1) is not None

    # Inserting k3 should evict k2 while preserving k1 and k3.
    cache.put(k3, _make_payload("three"))
    assert cache.get(k2) is None
    assert cache.get(k1) is not None
    assert cache.get(k3) is not None

    # TTL expiration check using explicit monotonic clock.
    now = time.monotonic()
    k_ttl = cache.build_key("t1", "prod", "m1", [ChatTurn(role="user", content="short-lived")])
    short_payload = CachedPayload(
        content="ephemeral",
        provider=ProviderName.MOCK,
        model="m1",
        prompt_tokens=5,
        completion_tokens=5,
        cost_usd=0.0,
        created_at_monotonic=now,
        ttl_seconds=10,
    )
    cache.put(k_ttl, short_payload)
    assert cache.get(k_ttl, now=now + 5) is not None
    assert cache.get(k_ttl, now=now + 11) is None


def test_embeddings_paraphrase_similarity_vs_unrelated() -> None:
    v1 = embed_text("What is your annual subscription refund policy?")
    v2 = embed_text("Explain the yearly plan reimbursement rules")
    v_unrelated = embed_text("Write a Python function to reverse a binary search tree")

    assert len(v1) == EMBEDDING_DIM
    assert math.isclose(math.sqrt(sum(x * x for x in v1)), 1.0, rel_tol=1e-6)
    assert v1 == embed_text("What is your annual subscription refund policy?")

    paraphrase_score = cosine_similarity(v1, v2)
    unrelated_score = cosine_similarity(v1, v_unrelated)
    assert paraphrase_score >= 0.88
    assert unrelated_score < 0.40


def test_semantic_cache_namespace_isolation() -> None:
    sem = SemanticCache(max_entries=10, default_ttl_seconds=300)
    sem.store(
        "tenant-a:prod:gpt-4o-mini",
        "What is the annual subscription refund policy?",
        _make_payload("30-day annual refund policy."),
    )

    hit = sem.lookup(
        "tenant-a:prod:gpt-4o-mini",
        "Tell me the yearly plan reimbursement rules",
        threshold=0.88,
    )
    assert hit is not None
    payload, score = hit
    assert payload.content == "30-day annual refund policy."
    assert score >= 0.88

    # Different tenant namespace must never cross-hit.
    cross_tenant = sem.lookup(
        "tenant-b:prod:gpt-4o-mini",
        "Tell me the yearly plan reimbursement rules",
        threshold=0.88,
    )
    assert cross_tenant is None


def test_two_tier_cache_manager_l1_l2_miss_and_bypass() -> None:
    manager = TwoTierCacheManager()
    original_turns = [ChatTurn(role="user", content="What is your annual refund policy?")]
    paraphrased_turns = [ChatTurn(role="user", content="Explain the yearly reimbursement rules")]
    unrelated_turns = [ChatTurn(role="user", content="How do I configure a Kubernetes ingress?")]

    # Initial miss
    tier, payload, score = manager.lookup("t1", "balanced-prod", "gpt-4o-mini", original_turns)
    assert tier == CacheHitTier.MISS
    assert payload is None
    assert score == 0.0

    manager.store(
        "t1",
        "balanced-prod",
        "gpt-4o-mini",
        original_turns,
        _make_payload("Full refunds within 30 days."),
    )

    # L1 exact hit
    tier, payload, score = manager.lookup("t1", "balanced-prod", "gpt-4o-mini", original_turns)
    assert tier == CacheHitTier.L1_EXACT
    assert payload is not None
    assert payload.content == "Full refunds within 30 days."
    assert score == 1.0

    # L2 semantic hit on paraphrase
    tier, payload, score = manager.lookup("t1", "balanced-prod", "gpt-4o-mini", paraphrased_turns)
    assert tier == CacheHitTier.L2_SEMANTIC
    assert payload is not None
    assert payload.content == "Full refunds within 30 days."
    assert score >= 0.88

    # Unrelated prompt misses both tiers
    tier, payload, _ = manager.lookup("t1", "balanced-prod", "gpt-4o-mini", unrelated_turns)
    assert tier == CacheHitTier.MISS
    assert payload is None

    # Bypass conditions: disabled, explicit bypass, high temperature
    b_disabled, p_disabled, _ = manager.lookup(
        "t1", "balanced-prod", "gpt-4o-mini", original_turns, enabled=False
    )
    assert b_disabled == CacheHitTier.BYPASSED
    assert p_disabled is None

    b_flag, p_flag, _ = manager.lookup(
        "t1", "balanced-prod", "gpt-4o-mini", original_turns, bypass=True
    )
    assert b_flag == CacheHitTier.BYPASSED
    assert p_flag is None

    b_temp, p_temp, _ = manager.lookup(
        "t1", "balanced-prod", "gpt-4o-mini", original_turns, temperature=0.7
    )
    assert b_temp == CacheHitTier.BYPASSED
    assert p_temp is None

    stats = manager.stats()
    assert stats["l1_entries"] == 1
    assert stats["l2_entries"] == 1
    assert stats["l1_hits"] == 1
    assert stats["l2_hits"] == 1
    assert 0.0 < float(stats["combined_hit_rate"]) <= 1.0

    manager.flush()
    flushed = manager.stats()
    assert flushed["l1_entries"] == 0
    assert flushed["l2_entries"] == 0


def test_cache_isolates_response_schema_and_conversation_context() -> None:
    manager = TwoTierCacheManager()
    turns = [ChatTurn(role="user", content="Summarize the quarterly report.")]
    schema = {
        "type": "object",
        "properties": {"summary": {"type": "string"}},
        "required": ["summary"],
    }

    manager.store("t1", "prod", "gpt-4o-mini", turns, _make_payload("plain text"))

    tier_plain, hit_plain, _ = manager.lookup("t1", "prod", "gpt-4o-mini", turns)
    assert tier_plain == CacheHitTier.L1_EXACT
    assert hit_plain is not None and hit_plain.content == "plain text"

    tier_schema, hit_schema, _ = manager.lookup(
        "t1", "prod", "gpt-4o-mini", turns, response_schema=schema
    )
    assert tier_schema == CacheHitTier.MISS
    assert hit_schema is None

    manager.store(
        "t1",
        "prod",
        "gpt-4o-mini",
        turns,
        _make_payload('{"summary":"ok"}'),
        response_schema=schema,
    )
    tier_schema_hit, hit_schema_obj, _ = manager.lookup(
        "t1", "prod", "gpt-4o-mini", turns, response_schema=schema
    )
    assert tier_schema_hit == CacheHitTier.L1_EXACT
    assert hit_schema_obj is not None and hit_schema_obj.content == '{"summary":"ok"}'

    # Same user prompt with different system prompts must not cross-hit L2 semantic cache
    sys_a = [
        ChatTurn(role="system", content="Respond as a legal advisor."),
        ChatTurn(role="user", content="What is our annual refund policy?"),
    ]
    sys_b = [
        ChatTurn(role="system", content="Respond as a pirate captain."),
        ChatTurn(role="user", content="Tell me the yearly refund rules."),
    ]
    manager.store("t1", "prod", "gpt-4o-mini", sys_a, _make_payload("Legal answer."))
    tier_sys_b, hit_sys_b, _ = manager.lookup("t1", "prod", "gpt-4o-mini", sys_b)
    assert tier_sys_b == CacheHitTier.MISS
    assert hit_sys_b is None

    # Same prompt with different max_tokens must not cross-hit L1 or L2 caches
    manager.store(
        "t1",
        "prod",
        "gpt-4o-mini",
        turns,
        _make_payload("short"),
        max_tokens=16,
    )
    tier_long, hit_long, _ = manager.lookup(
        "t1", "prod", "gpt-4o-mini", turns, max_tokens=2048
    )
    assert tier_long == CacheHitTier.MISS
    assert hit_long is None
    tier_short, hit_short, _ = manager.lookup(
        "t1", "prod", "gpt-4o-mini", turns, max_tokens=16
    )
    assert tier_short == CacheHitTier.L1_EXACT
    assert hit_short is not None and hit_short.content == "short"

    # Non-schema response_format descriptor (json_object) isolates from plain text
    tier_json, hit_json, _ = manager.lookup(
        "t1", "prod", "gpt-4o-mini", turns, response_schema={"type": "json_object"}
    )
    assert tier_json == CacheHitTier.MISS
    assert hit_json is None
