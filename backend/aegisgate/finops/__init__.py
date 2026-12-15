"""FinOps authentication, sliding-window rate limiting, budgets, and HMAC webhooks."""

from aegisgate.finops.auth import (
    generate_virtual_key,
    has_scope,
    hash_api_key,
    verify_api_key,
)
from aegisgate.finops.budget import BudgetEnforcer, BudgetStatus
from aegisgate.finops.rate_limiter import SlidingWindowRateLimiter
from aegisgate.finops.webhooks import (
    DispatchedWebhookEvent,
    WebhookDispatcher,
    sign_webhook_payload,
    verify_webhook_signature,
)

__all__ = [
    "BudgetEnforcer",
    "BudgetStatus",
    "DispatchedWebhookEvent",
    "SlidingWindowRateLimiter",
    "WebhookDispatcher",
    "generate_virtual_key",
    "has_scope",
    "hash_api_key",
    "sign_webhook_payload",
    "verify_api_key",
    "verify_webhook_signature",
]
