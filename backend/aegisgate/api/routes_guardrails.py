"""Interactive Firewall & Reversible PII Vault sandbox endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from aegisgate.api.deps import get_gateway
from aegisgate.core.gateway import GatewayService
from aegisgate.domain.enums import PIIMode
from aegisgate.schemas.analytics import (
    GuardrailFindingRead,
    GuardrailInspectRequest,
    GuardrailInspectResponse,
)

router = APIRouter(prefix="/api/v1/guardrails", tags=["guardrails"])


@router.post("/inspect", response_model=GuardrailInspectResponse)
async def inspect_guardrails(
    payload: GuardrailInspectRequest,
    gateway: GatewayService = Depends(get_gateway),
) -> GuardrailInspectResponse:
    """Run inbound prompt-injection and reversible PII vault analysis on arbitrary text."""
    try:
        pii_mode = PIIMode(payload.pii_mode.strip().lower())
    except ValueError:
        pii_mode = PIIMode.VAULT_REHYDRATE

    decision, vaulted_text, rehydrated_preview = gateway.firewall.inspect_text(
        payload.text,
        pii_mode=pii_mode,
        block_injections=payload.block_injections,
        injection_threshold=payload.injection_threshold,
    )
    return GuardrailInspectResponse(
        action=decision.action.value,
        risk_score=round(decision.risk_score, 4),
        reason=decision.reason,
        vaulted_text=vaulted_text,
        rehydrated_preview=rehydrated_preview,
        pii_map=decision.vault_map,
        findings=[
            GuardrailFindingRead(
                category=f.category,
                rule=f.rule,
                severity=round(f.severity, 3),
                snippet=f.snippet,
            )
            for f in decision.findings
        ],
    )
