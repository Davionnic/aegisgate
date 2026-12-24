"""Unit tests for token estimation and longest-match-first model pricing lookup."""

from __future__ import annotations

import pytest

from aegisgate.providers import pricing


def test_estimate_tokens_handles_none_and_whitespace() -> None:
    assert pricing.estimate_tokens("") == 0
    assert pricing.estimate_tokens("   \n\t ") == 0
    assert pricing.estimate_tokens(None) == 0  # type: ignore[arg-type]
    assert pricing.estimate_tokens("hello") == 2


def test_lookup_model_pricing_prefers_longest_match(monkeypatch: pytest.MonkeyPatch) -> None:
    custom = {
        "acme-llm": (1.0, 2.0),
        "acme-llm-mini": (0.1, 0.2),
    }
    monkeypatch.setattr(pricing, "MODEL_PRICING", custom)
    monkeypatch.setattr(
        pricing,
        "_PRICING_BY_LENGTH",
        tuple(sorted(custom.items(), key=lambda item: len(item[0]), reverse=True)),
    )
    assert pricing._lookup_model_pricing("ACME-LLM-MINI-2026") == (0.1, 0.2)
    assert pricing._lookup_model_pricing("acme-llm-2026") == (1.0, 2.0)
    assert pricing._lookup_model_pricing("") == pricing._FALLBACK_PRICING
