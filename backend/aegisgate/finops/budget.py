"""Tenant and virtual-key monthly budget enforcement."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(slots=True)
class BudgetStatus:
    """Result of evaluating tenant and virtual-key spend against monthly budgets."""

    allowed: bool
    remaining_usd: float
    utilization_pct: float
    warning_triggered: bool
    reason: str | None = None


class BudgetEnforcer:
    """Enforces monthly USD spend caps at both tenant and virtual-key levels."""

    WARNING_THRESHOLD_PCT: float = 80.0

    @classmethod
    def check(
        cls,
        tenant_budget: float,
        tenant_spent: float,
        key_budget: float,
        key_spent: float,
        estimated_cost: float = 0.0,
    ) -> BudgetStatus:
        """Evaluate whether a request fits within tenant and virtual-key monthly budgets."""
        inputs = (tenant_budget, tenant_spent, key_budget, key_spent, estimated_cost)
        if not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in inputs
        ):
            return BudgetStatus(
                allowed=False,
                remaining_usd=0.0,
                utilization_pct=100.0,
                warning_triggered=True,
                reason="Budget check failed closed due to non-finite numeric input",
            )
        est = max(0.0, estimated_cost)
        tenant_remaining = max(0.0, tenant_budget - tenant_spent)
        key_remaining = max(0.0, key_budget - key_spent)
        effective_remaining = round(min(tenant_remaining, key_remaining), 6)

        projected_tenant = tenant_spent + est
        projected_key = key_spent + est

        tenant_util = (projected_tenant / tenant_budget * 100.0) if tenant_budget > 0 else 100.0
        key_util = (projected_key / key_budget * 100.0) if key_budget > 0 else 100.0
        utilization_pct = round(max(tenant_util, key_util), 2)
        warning_triggered = utilization_pct >= cls.WARNING_THRESHOLD_PCT

        if tenant_budget <= 0 or projected_tenant > tenant_budget:
            return BudgetStatus(
                allowed=False,
                remaining_usd=effective_remaining,
                utilization_pct=utilization_pct,
                warning_triggered=True,
                reason=(
                    f"Tenant monthly budget exceeded "
                    f"(${projected_tenant:.4f} > ${tenant_budget:.4f})"
                ),
            )

        if key_budget <= 0 or projected_key > key_budget:
            return BudgetStatus(
                allowed=False,
                remaining_usd=effective_remaining,
                utilization_pct=utilization_pct,
                warning_triggered=True,
                reason=(
                    f"Virtual key monthly budget exceeded "
                    f"(${projected_key:.4f} > ${key_budget:.4f})"
                ),
            )

        return BudgetStatus(
            allowed=True,
            remaining_usd=effective_remaining,
            utilization_pct=utilization_pct,
            warning_triggered=warning_triggered,
            reason=None,
        )
