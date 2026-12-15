"""Unified bidirectional GuardrailFirewall pipeline."""

from __future__ import annotations

from typing import Any

from aegisgate.domain.enums import GuardrailAction, PIIMode
from aegisgate.domain.types import ChatTurn, GuardrailDecision, GuardrailFinding
from aegisgate.guardrails.injection import PromptInjectionScanner
from aegisgate.guardrails.output_guard import OutputGuardrail
from aegisgate.guardrails.pii_vault import PIIVault, StreamingPIIRehydrator


class GuardrailFirewall:
    """Coordinates inbound injection scanning, PII vaulting, rehydration, and output validation."""

    def __init__(
        self,
        pii_vault: PIIVault | None = None,
        injection_scanner: PromptInjectionScanner | None = None,
        output_guard: OutputGuardrail | None = None,
    ) -> None:
        self.pii_vault = pii_vault or PIIVault()
        self.injection_scanner = injection_scanner or PromptInjectionScanner()
        self.output_guard = output_guard or OutputGuardrail()

    def inspect_inbound(
        self,
        messages: list[ChatTurn],
        *,
        pii_mode: PIIMode,
        block_injections: bool,
        injection_threshold: float,
    ) -> GuardrailDecision:
        """Inspect inbound chat messages for prompt injection and apply PII vaulting."""
        findings: list[GuardrailFinding] = []
        vault_map: dict[str, str] = {}
        sanitized_messages: list[ChatTurn] = []
        max_risk = 0.0
        pii_count = 0

        for turn in messages:
            turn_risk, inj_findings = self.injection_scanner.scan(turn.content)
            if turn_risk > max_risk:
                max_risk = turn_risk
            findings.extend(inj_findings)

            if pii_mode != PIIMode.OFF:
                vaulted_content, vault_map, pii_findings = self.pii_vault.vault_text(
                    turn.content,
                    existing_map=vault_map,
                )
                pii_count += len(pii_findings)
                findings.extend(pii_findings)
                sanitized_messages.append(ChatTurn(role=turn.role, content=vaulted_content))
            else:
                sanitized_messages.append(ChatTurn(role=turn.role, content=turn.content))

        if block_injections and max_risk >= injection_threshold:
            return GuardrailDecision(
                action=GuardrailAction.BLOCKED,
                risk_score=max_risk,
                reason=(
                    f"Prompt injection blocked "
                    f"(risk={max_risk:.2f} >= {injection_threshold:.2f})"
                ),
                findings=findings,
                vault_map=vault_map,
                sanitized_messages=sanitized_messages,
            )

        if pii_mode != PIIMode.OFF and pii_count > 0:
            return GuardrailDecision(
                action=GuardrailAction.REDACTED,
                risk_score=max_risk,
                reason=f"Redacted {pii_count} PII item(s)",
                findings=findings,
                vault_map=vault_map,
                sanitized_messages=sanitized_messages,
            )

        return GuardrailDecision(
            action=GuardrailAction.ALLOW,
            risk_score=max_risk,
            reason=None,
            findings=findings,
            vault_map=vault_map,
            sanitized_messages=sanitized_messages,
        )

    def inspect_text(
        self,
        text: str,
        *,
        pii_mode: PIIMode,
        block_injections: bool,
        injection_threshold: float,
    ) -> tuple[GuardrailDecision, str, str]:
        """Run firewall inspection on a single text snippet for the interactive Firewall Lab."""
        decision = self.inspect_inbound(
            [ChatTurn(role="user", content=text)],
            pii_mode=pii_mode,
            block_injections=block_injections,
            injection_threshold=injection_threshold,
        )
        vaulted_text = (
            decision.sanitized_messages[0].content if decision.sanitized_messages else text
        )
        rehydrated_preview = self.rehydrate_output(vaulted_text, decision.vault_map, pii_mode)
        return decision, vaulted_text, rehydrated_preview

    def rehydrate_output(
        self,
        text: str,
        vault_map: dict[str, str],
        pii_mode: PIIMode,
    ) -> str:
        """Rehydrate vaulted PII placeholders only when `pii_mode == VAULT_REHYDRATE`."""
        if pii_mode != PIIMode.VAULT_REHYDRATE or not vault_map:
            return text
        return self.pii_vault.rehydrate_text(text, vault_map)

    def create_stream_rehydrator(
        self,
        vault_map: dict[str, str],
        pii_mode: PIIMode,
    ) -> StreamingPIIRehydrator:
        """Create a chunk-safe streaming rehydrator (or no-op passthrough if disabled)."""
        if pii_mode != PIIMode.VAULT_REHYDRATE or not vault_map:
            return StreamingPIIRehydrator({})
        return StreamingPIIRehydrator(vault_map)

    def validate_output(
        self,
        text: str,
        response_schema: dict[str, Any] | None = None,
    ) -> list[GuardrailFinding]:
        """Validate model output against secret-leak rules and optional JSON Schema."""
        return self.output_guard.validate(text, response_schema=response_schema)
