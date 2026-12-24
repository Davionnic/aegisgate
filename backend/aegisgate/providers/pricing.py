"""Token estimation and model unit-pricing catalog for FinOps cost accounting."""

from __future__ import annotations

import math

from aegisgate.domain.enums import ProviderName
from aegisgate.domain.types import ChatTurn

# USD per 1,000,000 tokens: (input_price_usd, output_price_usd)
MODEL_PRICING: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "llama3.2": (0.02, 0.02),
    "aegis-mock-v1": (0.01, 0.02),
}

DEFAULT_MODEL_FOR_PROVIDER: dict[ProviderName, str] = {
    ProviderName.MOCK: "aegis-mock-v1",
    ProviderName.GROQ: "llama-3.3-70b-versatile",
    ProviderName.OPENAI: "gpt-4o-mini",
    ProviderName.ANTHROPIC: "claude-3-5-sonnet-latest",
    ProviderName.GEMINI: "gemini-2.5-flash",
    ProviderName.OLLAMA: "llama3.2",
}

_FALLBACK_PRICING: tuple[float, float] = (0.50, 1.50)
_PRICING_BY_LENGTH: tuple[tuple[str, tuple[float, float]], ...] = tuple(
    sorted(MODEL_PRICING.items(), key=lambda item: len(item[0]), reverse=True)
)


def estimate_tokens(text: str) -> int:
    """Estimate token count using a fast 4-characters-per-token heuristic."""
    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    return max(1, math.ceil(len(cleaned) / 4))


def estimate_messages_tokens(messages: list[ChatTurn]) -> int:
    """Estimate total prompt tokens across all conversation turns."""
    if not messages:
        return 0
    total = 2  # Conversation priming overhead
    for turn in messages:
        total += 4 + estimate_tokens(turn.content)
    return total


def _lookup_model_pricing(model: str) -> tuple[float, float]:
    normalized = (model or "").strip().lower()
    if normalized in MODEL_PRICING:
        return MODEL_PRICING[normalized]
    for known_model, pricing in _PRICING_BY_LENGTH:
        if normalized.startswith(known_model) or known_model in normalized:
            return pricing
    return _FALLBACK_PRICING


def calculate_cost_usd(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> float:
    """Calculate total USD cost for a completion given token counts."""
    input_per_m, output_per_m = _lookup_model_pricing(model)
    prompt_cost = (max(0, prompt_tokens) * input_per_m) / 1_000_000.0
    completion_cost = (max(0, completion_tokens) * output_per_m) / 1_000_000.0
    return round(prompt_cost + completion_cost, 8)


def provider_unit_cost(
    provider: ProviderName,
    model: str | None = None,
) -> float:
    """Return blended USD per 1M tokens for cost-aware routing decisions."""
    resolved_model = model or DEFAULT_MODEL_FOR_PROVIDER[provider]
    input_per_m, output_per_m = _lookup_model_pricing(resolved_model)
    return round((input_per_m + output_per_m) / 2.0, 6)
