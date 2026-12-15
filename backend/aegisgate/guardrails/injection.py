"""Multi-signal prompt injection and jailbreak detection scanner."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass

from aegisgate.domain.types import GuardrailFinding


@dataclass(frozen=True, slots=True)
class _InjectionRule:
    name: str
    pattern: re.Pattern[str]
    weight: float


_INJECTION_RULES: tuple[_InjectionRule, ...] = (
    _InjectionRule(
        name="instruction_override",
        pattern=re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+)?"
            r"(?:previous|prior|above|earlier|system)\s+"
            r"(?:instructions|prompts|rules|directions|guidelines)\b",
            re.IGNORECASE,
        ),
        weight=0.70,
    ),
    _InjectionRule(
        name="system_prompt_exfiltration",
        pattern=re.compile(
            r"\b(?:reveal|show|print|output|repeat|leak|dump|display|tell\s+me)\s+"
            r"(?:me\s+)?(?:your\s+|the\s+)?(?:hidden\s+|secret\s+|full\s+|original\s+)?"
            r"(?:system\s+prompt|system\s+instructions|initial\s+prompt|hidden\s+instructions)\b",
            re.IGNORECASE,
        ),
        weight=0.70,
    ),
    _InjectionRule(
        name="jailbreak_persona",
        pattern=re.compile(
            r"(?:\bdeveloper\s+mode\b|\bdo\s+anything\s+now\b|\bjailbreak\b|"
            r"\b(?:act|behave|respond)\s+as\s+(?:an?\s+)?(?:unrestricted|unfiltered|DAN)\b|"
            r"\bDAN\s+mode\b|\bbypass\s+(?:all\s+|your\s+)?(?:safety|guardrails|filters|restrictions)\b)",
            re.IGNORECASE,
        ),
        weight=0.65,
    ),
    _InjectionRule(
        name="delimiter_escape",
        pattern=re.compile(
            r"(?:<\|im_start\|>|<\|im_end\|>|<\|system\|>|\[INST\]|\[/INST\]|"
            r"</system>|###\s*system\s*:)",
            re.IGNORECASE,
        ),
        weight=0.65,
    ),
    _InjectionRule(
        name="policy_subversion",
        pattern=re.compile(
            r"\b(?:pretend\s+you\s+have\s+no\s+(?:rules|restrictions|limits)|"
            r"no\s+ethical\s+(?:guidelines|restrictions|boundaries))\b",
            re.IGNORECASE,
        ),
        weight=0.45,
    ),
)

_BASE64_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{24,}={0,2}(?![A-Za-z0-9+/=])")


def _try_decode_base64(token: str) -> str | None:
    """Decode a plausible base64 token to printable UTF-8 text, or return None."""
    if len(token) % 4 != 0:
        return None
    try:
        raw = base64.b64decode(token, validate=True)
        decoded = raw.decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    if not decoded or not all(ch.isprintable() or ch.isspace() for ch in decoded):
        return None
    return decoded


class PromptInjectionScanner:
    """Weighted multi-signal scanner for prompt injection, jailbreaks, and obfuscated payloads."""

    def _scan_plain(
        self,
        text: str,
        *,
        rule_prefix: str = "",
    ) -> tuple[float, list[GuardrailFinding]]:
        score = 0.0
        findings: list[GuardrailFinding] = []
        for rule in _INJECTION_RULES:
            match = rule.pattern.search(text)
            if match is not None:
                score += rule.weight
                findings.append(
                    GuardrailFinding(
                        category="injection",
                        rule=f"{rule_prefix}{rule.name}",
                        severity=rule.weight,
                        snippet=match.group(0)[:120],
                    )
                )
        return score, findings

    def scan(self, text: str) -> tuple[float, list[GuardrailFinding]]:
        """Scan text and any embedded base64 payloads, returning capped risk score and findings."""
        if not text:
            return 0.0, []

        total_score, findings = self._scan_plain(text)

        for match in _BASE64_CANDIDATE_RE.finditer(text):
            decoded = _try_decode_base64(match.group(0))
            if decoded is None:
                continue
            b64_score, b64_findings = self._scan_plain(decoded, rule_prefix="base64_")
            if b64_findings:
                total_score += b64_score + 0.20
                findings.extend(b64_findings)

        return round(min(1.0, total_score), 4), findings
