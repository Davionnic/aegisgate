"""Core enums shared across routing, caching, guardrails, and telemetry."""

from __future__ import annotations

from enum import StrEnum


class ProviderName(StrEnum):
    """Supported upstream LLM providers."""

    MOCK = "mock"
    GROQ = "groq"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GEMINI = "gemini"
    OLLAMA = "ollama"


class RoutingStrategy(StrEnum):
    """Provider ordering strategy for a routing policy."""

    PRIORITY = "priority"
    LOWEST_LATENCY = "lowest_latency"
    LOWEST_COST = "lowest_cost"
    WEIGHTED_CANARY = "weighted_canary"


class CircuitState(StrEnum):
    """Circuit breaker finite state machine states."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CacheHitTier(StrEnum):
    """Outcome of two-tier cache lookup."""

    MISS = "miss"
    L1_EXACT = "l1_exact"
    L2_SEMANTIC = "l2_semantic"
    BYPASSED = "bypassed"


class GuardrailAction(StrEnum):
    """Action taken by the bidirectional guardrail firewall."""

    ALLOW = "allow"
    REDACTED = "redacted"
    BLOCKED = "blocked"


class PIIMode(StrEnum):
    """PII handling mode for outbound prompts and inbound responses."""

    OFF = "off"
    REDACT_ONLY = "redact_only"
    VAULT_REHYDRATE = "vault_rehydrate"


class KeyScope(StrEnum):
    """Authorization scopes for virtual API keys."""

    CHAT = "chat"
    READ_TELEMETRY = "telemetry:read"
    ADMIN = "admin"
