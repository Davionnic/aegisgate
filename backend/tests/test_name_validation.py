"""Validation tests for blank virtual key and routing policy names."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from aegisgate.schemas.management import RoutingPolicyCreate, RoutingPolicyUpdate, VirtualKeyCreate


@pytest.mark.parametrize("blank", ["  ", "\t\n", " a "])
def test_virtual_key_rejects_blank_or_short_name(blank: str) -> None:
    with pytest.raises(ValidationError):
        VirtualKeyCreate(tenant_id="tenant-1", name=blank)


def test_virtual_key_strips_name() -> None:
    key = VirtualKeyCreate(tenant_id="tenant-1", name="  CI Runner  ")
    assert key.name == "CI Runner"


@pytest.mark.parametrize("blank", ["  ", "\n ", " x "])
def test_policy_create_and_update_reject_blank_or_short_name(blank: str) -> None:
    with pytest.raises(ValidationError):
        RoutingPolicyCreate(slug="my-policy", name=blank)
    with pytest.raises(ValidationError):
        RoutingPolicyUpdate(name=blank)


def test_policy_create_and_update_strip_name() -> None:
    created = RoutingPolicyCreate(slug="my-policy", name="  Prod Balanced  ")
    assert created.name == "Prod Balanced"
    updated = RoutingPolicyUpdate(name="  Fast Tier ")
    assert updated.name == "Fast Tier"
