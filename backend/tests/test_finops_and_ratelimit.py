"""Unit tests for FinOps auth, sliding-window rate limits, budgets, and HMAC webhooks."""

from __future__ import annotations

import asyncio

from aegisgate.finops import (
    BudgetEnforcer,
    SlidingWindowRateLimiter,
    WebhookDispatcher,
    generate_virtual_key,
    has_scope,
    hash_api_key,
    sign_webhook_payload,
    verify_api_key,
    verify_webhook_signature,
)


def test_virtual_key_generation_hashing_and_scopes() -> None:
    raw_key, key_prefix, key_hash = generate_virtual_key("prod")
    assert raw_key.startswith("ag_prod_")
    assert key_prefix == raw_key[:16]
    assert len(key_hash) == 64
    assert key_hash == hash_api_key(raw_key)
    assert verify_api_key(raw_key, key_hash) is True
    assert verify_api_key(raw_key + "x", key_hash) is False

    assert has_scope(["chat", "telemetry:read"], "chat") is True
    assert has_scope(["chat"], "telemetry:read") is False
    assert has_scope(["admin"], "telemetry:read") is True


def test_sliding_window_rate_limiter_rpm_tpm_and_window_rollover() -> None:
    limiter = SlidingWindowRateLimiter(window_seconds=60.0)
    t0 = 1000.0

    # RPM limit = 2, TPM limit = 100
    r1 = limiter.check_and_consume("key-1", rpm_limit=2, tpm_limit=100, estimated_tokens=40, now=t0)
    assert r1.allowed is True
    assert r1.remaining_requests == 1
    assert r1.remaining_tokens == 60

    r2 = limiter.check_and_consume(
        "key-1", rpm_limit=2, tpm_limit=100, estimated_tokens=40, now=t0 + 10.0
    )
    assert r2.allowed is True
    assert r2.remaining_requests == 0
    assert r2.remaining_tokens == 20

    # 3rd request within 60s violates RPM
    r3 = limiter.check_and_consume(
        "key-1", rpm_limit=2, tpm_limit=100, estimated_tokens=5, now=t0 + 20.0
    )
    assert r3.allowed is False
    assert r3.reason is not None and "RPM" in r3.reason
    assert r3.retry_after_seconds > 0.0

    # TPM violation on a fresh key with high RPM
    t_ok = limiter.check_and_consume(
        "key-2", rpm_limit=10, tpm_limit=50, estimated_tokens=30, now=t0
    )
    assert t_ok.allowed is True
    t_over = limiter.check_and_consume(
        "key-2", rpm_limit=10, tpm_limit=50, estimated_tokens=25, now=t0 + 5.0
    )
    assert t_over.allowed is False
    assert t_over.reason is not None and "TPM" in t_over.reason

    # After 60s window passes, key-1 has capacity again
    r_after = limiter.check_and_consume(
        "key-1", rpm_limit=2, tpm_limit=100, estimated_tokens=40, now=t0 + 61.0
    )
    assert r_after.allowed is True

    limiter.reset()
    r_reset = limiter.check_and_consume(
        "key-2", rpm_limit=10, tpm_limit=50, estimated_tokens=50, now=t0 + 6.0
    )
    assert r_reset.allowed is True


def test_sliding_window_rate_limiter_does_not_leak_rejected_keys() -> None:
    limiter = SlidingWindowRateLimiter(window_seconds=60.0)
    res = limiter.check_and_consume(
        "never-allowed", rpm_limit=0, tpm_limit=100, estimated_tokens=1, now=10.0
    )
    assert res.allowed is False
    assert "never-allowed" not in limiter._requests
    assert "never-allowed" not in limiter._tokens


def test_sliding_window_rate_limiter_rejects_invalid_window() -> None:
    import pytest

    for bad in (0, -1.0, float("nan"), float("inf"), float("-inf"), True):
        with pytest.raises(ValueError, match="window_seconds"):
            SlidingWindowRateLimiter(window_seconds=bad)


def test_budget_enforcer_warnings_and_cutoffs() -> None:
    ok = BudgetEnforcer.check(
        tenant_budget=100.0,
        tenant_spent=20.0,
        key_budget=50.0,
        key_spent=10.0,
        estimated_cost=0.5,
    )
    assert ok.allowed is True
    assert ok.warning_triggered is False
    assert ok.remaining_usd == 40.0

    warn = BudgetEnforcer.check(
        tenant_budget=100.0,
        tenant_spent=85.0,
        key_budget=50.0,
        key_spent=10.0,
        estimated_cost=0.5,
    )
    assert warn.allowed is True
    assert warn.warning_triggered is True
    assert warn.utilization_pct >= 85.0

    tenant_over = BudgetEnforcer.check(
        tenant_budget=100.0,
        tenant_spent=99.9,
        key_budget=50.0,
        key_spent=10.0,
        estimated_cost=0.5,
    )
    assert tenant_over.allowed is False
    assert tenant_over.reason is not None and "Tenant" in tenant_over.reason

    key_over = BudgetEnforcer.check(
        tenant_budget=100.0,
        tenant_spent=20.0,
        key_budget=25.0,
        key_spent=25.0,
        estimated_cost=0.01,
    )
    assert key_over.allowed is False
    assert key_over.reason is not None and "Virtual key" in key_over.reason


def test_budget_enforcer_fails_closed_on_non_finite_inputs() -> None:
    for bad in (float("nan"), float("inf"), float("-inf")):
        res = BudgetEnforcer.check(
            tenant_budget=100.0,
            tenant_spent=0.0,
            key_budget=50.0,
            key_spent=0.0,
            estimated_cost=bad,
        )
        assert res.allowed is False
        assert res.warning_triggered is True
        assert res.remaining_usd == 0.0
        assert res.reason is not None and "non-finite" in res.reason


def test_webhook_hmac_signing_and_verification() -> None:
    secret = "whsec_super_secret_key"
    payload = b'{"event":"budget.threshold","data":{"utilization_pct":85.0}}'
    sig = sign_webhook_payload(secret, payload)

    assert sig.startswith("sha256=")
    assert verify_webhook_signature(secret, payload, sig) is True
    assert verify_webhook_signature("wrong_secret", payload, sig) is False
    assert verify_webhook_signature(secret, payload + b" ", sig) is False


def test_webhook_dispatcher_records_events_in_memory() -> None:
    dispatcher = WebhookDispatcher(timeout_seconds=1.0, deliver_http=False)
    event = asyncio.run(
        dispatcher.dispatch(
            url="https://hooks.example.test/aegisgate",
            secret="whsec_test_1234",
            event_type="guardrail.blocked",
            payload={"trace_id": "tr_123", "risk_score": 0.92},
        )
    )

    assert event.event_type == "guardrail.blocked"
    assert event.signature.startswith("sha256=")
    assert len(dispatcher.dispatched_events) == 1
    assert dispatcher.dispatched_events[0] is event

    dispatcher.clear_history()
    assert dispatcher.dispatched_events == []
