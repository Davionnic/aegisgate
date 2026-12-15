"""Domain primitives, enums, and internal data structures."""

from aegisgate.domain.enums import (
    CacheHitTier,
    CircuitState,
    GuardrailAction,
    KeyScope,
    PIIMode,
    ProviderName,
    RoutingStrategy,
)
from aegisgate.domain.types import (
    ChatTurn,
    GatewayExecutionResult,
    GuardrailDecision,
    GuardrailFinding,
    InternalChatRequest,
    ProviderAttemptOutcome,
    ProviderCompletion,
    ProviderStreamDelta,
    ProviderTransientError,
    RateLimitResult,
    SpanEvent,
)

__all__ = [
    "CacheHitTier",
    "ChatTurn",
    "CircuitState",
    "GatewayExecutionResult",
    "GuardrailAction",
    "GuardrailDecision",
    "GuardrailFinding",
    "InternalChatRequest",
    "KeyScope",
    "PIIMode",
    "ProviderAttemptOutcome",
    "ProviderCompletion",
    "ProviderName",
    "ProviderStreamDelta",
    "ProviderTransientError",
    "RateLimitResult",
    "RoutingStrategy",
    "SpanEvent",
]
