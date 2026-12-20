"""Validation tests for routing policy canary_weights."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from aegisgate.schemas.management import RoutingPolicyCreate, RoutingPolicyUpdate


def test_canary_weights_normalizes_provider_names() -> None:
    created = RoutingPolicyCreate(
        slug="canary-test",
        name="Canary Test",
        strategy="weighted_canary",
        canary_weights={" Groq ": 0.7, "OPENAI": 0.3},
    )
    assert created.canary_weights == {"groq": 0.7, "openai": 0.3}
    updated = RoutingPolicyUpdate(canary_weights={"Mock": 1.0})
    assert updated.canary_weights == {"mock": 1.0}


def test_canary_weights_rejects_unknown_provider() -> None:
    with pytest.raises(ValidationError, match="Unknown provider"):
        RoutingPolicyCreate(
            slug="canary-bad",
            name="Canary Bad",
            canary_weights={"openaai": 0.5},
        )


@pytest.mark.parametrize("bad_weight", [-0.1, math.nan, math.inf, -math.inf])
def test_canary_weights_rejects_negative_or_non_finite_weights(bad_weight: float) -> None:
    with pytest.raises(ValidationError):
        RoutingPolicyCreate(
            slug="canary-bad-w",
            name="Canary Bad Weight",
            canary_weights={"groq": bad_weight},
        )
    with pytest.raises(ValidationError):
        RoutingPolicyUpdate(canary_weights={"groq": bad_weight})
