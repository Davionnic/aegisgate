"""Outbound/model-response guardrail for secret leakage and JSON Schema compliance."""

from __future__ import annotations

import json
import re
from typing import Any

import jsonschema
from referencing.exceptions import Unresolvable

from aegisgate.domain.types import GuardrailFinding

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str], float], ...] = (
    (
        "leaked_api_key",
        re.compile(
            r"\b(?:sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})\b"
        ),
        0.95,
    ),
    (
        "leaked_private_key",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
        1.0,
    ),
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"Invalid JSON constant: {token}")


class OutputGuardrail:
    """Validates LLM output for accidental secret leakage and optional JSON Schema conformance."""

    @staticmethod
    def _parse_json_output(text: str) -> Any:
        stripped = text.strip()
        try:
            return json.loads(stripped, parse_constant=_reject_json_constant)
        except json.JSONDecodeError:
            fence = _JSON_FENCE_RE.search(stripped)
            if fence is not None:
                return json.loads(fence.group(1), parse_constant=_reject_json_constant)
            raise

    def validate(
        self,
        text: str,
        response_schema: dict[str, Any] | None = None,
    ) -> list[GuardrailFinding]:
        """Inspect model response text for leaked secrets and schema violations."""
        findings: list[GuardrailFinding] = []

        for rule_name, pattern, severity in _SECRET_PATTERNS:
            match = pattern.search(text)
            if match is not None:
                raw = match.group(0)
                snippet = f"{raw[:4]}***{raw[-2:]}" if len(raw) > 8 else "***"
                findings.append(
                    GuardrailFinding(
                        category="output_secret",
                        rule=rule_name,
                        severity=severity,
                        snippet=snippet,
                    )
                )

        if response_schema is not None:
            effective_schema: dict[str, Any] | None = response_schema
            if len(response_schema) == 1 and response_schema.get("type") == "text":
                effective_schema = None
            elif len(response_schema) == 1 and response_schema.get("type") == "json_object":
                effective_schema = {"type": "object"}
        else:
            effective_schema = None

        if effective_schema is not None:
            try:
                parsed = self._parse_json_output(text)
            except (json.JSONDecodeError, ValueError) as exc:
                findings.append(
                    GuardrailFinding(
                        category="output_schema",
                        rule="invalid_json",
                        severity=0.80,
                        snippet=str(exc)[:160],
                    )
                )
            else:
                try:
                    jsonschema.validate(instance=parsed, schema=effective_schema)
                except (jsonschema.SchemaError, Unresolvable) as exc:
                    findings.append(
                        GuardrailFinding(
                            category="output_schema",
                            rule="invalid_schema",
                            severity=0.80,
                            snippet=getattr(exc, "message", str(exc))[:160],
                        )
                    )
                except jsonschema.ValidationError as exc:
                    findings.append(
                        GuardrailFinding(
                            category="output_schema",
                            rule="schema_violation",
                            severity=0.80,
                            snippet=exc.message[:160],
                        )
                    )

        return findings
