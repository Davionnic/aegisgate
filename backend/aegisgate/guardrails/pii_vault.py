"""PII detection, deterministic tokenization vault, and chunk-safe SSE stream rehydrator."""

from __future__ import annotations

import re
from dataclasses import dataclass

from aegisgate.domain.types import GuardrailFinding


def luhn_check(candidate: str) -> bool:
    """Validate a credit card number using the Luhn mod-10 checksum."""
    digits = [int(ch) for ch in candidate if ch.isdigit()]
    if len(digits) < 13 or len(digits) > 19:
        return False
    checksum = 0
    parity = len(digits) % 2
    for idx, digit in enumerate(digits):
        value = digit
        if idx % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        checksum += value
    return checksum % 10 == 0


@dataclass(frozen=True, slots=True)
class _PIIRule:
    pii_type: str
    pattern: re.Pattern[str]
    severity: float
    require_luhn: bool = False


_PII_RULES: tuple[_PIIRule, ...] = (
    _PIIRule(
        pii_type="API_KEY",
        pattern=re.compile(
            r"\b(?:sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})\b"
        ),
        severity=0.95,
    ),
    _PIIRule(
        pii_type="EMAIL",
        pattern=re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        severity=0.65,
    ),
    _PIIRule(
        pii_type="SSN",
        pattern=re.compile(r"\b(?!000|666|9\d{2})\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"),
        severity=0.90,
    ),
    _PIIRule(
        pii_type="CREDIT_CARD",
        pattern=re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)"),
        severity=0.90,
        require_luhn=True,
    ),
    _PIIRule(
        pii_type="IPV4",
        pattern=re.compile(
            r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
            r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b"
        ),
        severity=0.50,
    ),
    _PIIRule(
        pii_type="PHONE",
        pattern=re.compile(
            r"(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}(?!\w)"
        ),
        severity=0.60,
    ),
)

_TOKEN_COUNTER_RE = re.compile(r"^\[PII_([A-Z0-9_]+)_(\d+)\]$")


def _mask_snippet(value: str) -> str:
    """Return a minimally exposing snippet for telemetry findings."""
    if len(value) <= 6:
        return "***"
    return f"{value[:3]}***{value[-2:]}"


@dataclass(frozen=True, slots=True)
class _SpanMatch:
    start: int
    end: int
    pii_type: str
    severity: float
    priority: int
    raw_value: str


class PIIVault:
    """Detects PII/secrets, replaces with deterministic placeholders, and rehydrates responses."""

    def vault_text(
        self,
        text: str,
        existing_map: dict[str, str] | None = None,
    ) -> tuple[str, dict[str, str], list[GuardrailFinding]]:
        """Replace PII in text with `[PII_<TYPE>_<N>]` tokens and return updated map + findings."""
        vault_map: dict[str, str] = dict(existing_map) if existing_map else {}
        reverse_map: dict[str, str] = {raw: token for token, raw in vault_map.items()}
        counters: dict[str, int] = {}

        for token in vault_map:
            parsed = _TOKEN_COUNTER_RE.match(token)
            if parsed:
                pii_type = parsed.group(1)
                number = int(parsed.group(2))
                counters[pii_type] = max(counters.get(pii_type, 0), number)

        candidates: list[_SpanMatch] = []
        for priority, rule in enumerate(_PII_RULES):
            for match in rule.pattern.finditer(text):
                raw_value = match.group(0)
                if rule.require_luhn and not luhn_check(raw_value):
                    continue
                candidates.append(
                    _SpanMatch(
                        start=match.start(),
                        end=match.end(),
                        pii_type=rule.pii_type,
                        severity=rule.severity,
                        priority=priority,
                        raw_value=raw_value,
                    )
                )

        if not candidates:
            return text, vault_map, []

        # Sort by start offset, then higher rule priority, then longer span.
        candidates.sort(key=lambda m: (m.start, m.priority, -(m.end - m.start)))

        selected: list[_SpanMatch] = []
        last_end = -1
        for cand in candidates:
            if cand.start >= last_end:
                selected.append(cand)
                last_end = cand.end

        findings: list[GuardrailFinding] = []
        parts: list[str] = []
        cursor = 0

        for item in selected:
            parts.append(text[cursor : item.start])
            placeholder = reverse_map.get(item.raw_value)
            if placeholder is None:
                next_num = counters.get(item.pii_type, 0) + 1
                counters[item.pii_type] = next_num
                placeholder = f"[PII_{item.pii_type}_{next_num}]"
                vault_map[placeholder] = item.raw_value
                reverse_map[item.raw_value] = placeholder
            parts.append(placeholder)
            findings.append(
                GuardrailFinding(
                    category="pii",
                    rule=f"pii_{item.pii_type.lower()}",
                    severity=item.severity,
                    snippet=_mask_snippet(item.raw_value),
                )
            )
            cursor = item.end

        parts.append(text[cursor:])
        return "".join(parts), vault_map, findings

    @staticmethod
    def rehydrate_text(text: str, vault_map: dict[str, str]) -> str:
        """Restore `[PII_...]` placeholders back to their original values."""
        if not vault_map or not text:
            return text
        result = text
        for placeholder, raw_value in vault_map.items():
            if placeholder in result:
                result = result.replace(placeholder, raw_value)
        return result


class StreamingPIIRehydrator:
    """Chunk-safe rehydrator that buffers partial `[PII_...` tokens across SSE boundaries."""

    def __init__(self, vault_map: dict[str, str]) -> None:
        self._vault_map = dict(vault_map)
        self._keys = tuple(self._vault_map.keys())
        self._buffer = ""

    def _replace_complete(self, text: str) -> str:
        result = text
        for placeholder, raw_value in self._vault_map.items():
            if placeholder in result:
                result = result.replace(placeholder, raw_value)
        return result

    def _is_token_prefix(self, tail: str) -> bool:
        return any(key.startswith(tail) and tail != key for key in self._keys)

    def feed(self, chunk: str) -> str:
        """Consume a streaming chunk and emit all text that cannot be a split PII placeholder."""
        if not chunk:
            return ""
        if not self._vault_map:
            return chunk

        self._buffer = self._replace_complete(self._buffer + chunk)

        # Check from the earliest '[' that could start a partial placeholder in the tail.
        hold_idx: int | None = None
        search_from = 0
        while True:
            bracket_pos = self._buffer.find("[", search_from)
            if bracket_pos == -1:
                break
            tail = self._buffer[bracket_pos:]
            if self._is_token_prefix(tail):
                hold_idx = bracket_pos
                break
            search_from = bracket_pos + 1

        if hold_idx is not None:
            emit = self._buffer[:hold_idx]
            self._buffer = self._buffer[hold_idx:]
            return emit

        emit = self._buffer
        self._buffer = ""
        return emit

    def flush(self) -> str:
        """Flush any remaining buffered text at stream completion."""
        if not self._buffer:
            return ""
        remaining = self._replace_complete(self._buffer)
        self._buffer = ""
        return remaining
