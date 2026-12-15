"""Per-key 60-second sliding-window RPM and TPM rate limiter."""

from __future__ import annotations

import time
from collections import deque

from aegisgate.domain.types import RateLimitResult


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter enforcing per-key RPM and TPM quotas."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")
        self.window_seconds = window_seconds
        self._requests: dict[str, deque[float]] = {}
        self._tokens: dict[str, deque[tuple[float, int]]] = {}

    def _prune(self, key_id: str, now: float) -> tuple[deque[float], deque[tuple[float, int]]]:
        cutoff = now - self.window_seconds
        req_window = self._requests.setdefault(key_id, deque())
        tok_window = self._tokens.setdefault(key_id, deque())

        while req_window and req_window[0] <= cutoff:
            req_window.popleft()
        while tok_window and tok_window[0][0] <= cutoff:
            tok_window.popleft()

        return req_window, tok_window

    def check_and_consume(
        self,
        key_id: str,
        rpm_limit: int,
        tpm_limit: int,
        estimated_tokens: int,
        *,
        now: float | None = None,
    ) -> RateLimitResult:
        """Evaluate RPM and TPM quotas for `key_id` and consume capacity if allowed."""
        current = time.monotonic() if now is None else now
        req_window, tok_window = self._prune(key_id, current)

        used_requests = len(req_window)
        used_tokens = sum(tokens for _, tokens in tok_window)
        requested_tokens = max(0, estimated_tokens)

        if used_requests + 1 > rpm_limit:
            retry_after = (
                max(0.1, (req_window[0] + self.window_seconds) - current)
                if req_window
                else self.window_seconds
            )
            return RateLimitResult(
                allowed=False,
                remaining_requests=0,
                remaining_tokens=max(0, tpm_limit - used_tokens),
                retry_after_seconds=round(retry_after, 3),
                reason=f"RPM limit exceeded ({used_requests}/{rpm_limit})",
            )

        if used_tokens + requested_tokens > tpm_limit:
            retry_after = (
                max(0.1, (tok_window[0][0] + self.window_seconds) - current)
                if tok_window
                else self.window_seconds
            )
            return RateLimitResult(
                allowed=False,
                remaining_requests=max(0, rpm_limit - used_requests),
                remaining_tokens=max(0, tpm_limit - used_tokens),
                retry_after_seconds=round(retry_after, 3),
                reason=f"TPM limit exceeded ({used_tokens + requested_tokens}/{tpm_limit})",
            )

        req_window.append(current)
        tok_window.append((current, requested_tokens))

        return RateLimitResult(
            allowed=True,
            remaining_requests=max(0, rpm_limit - (used_requests + 1)),
            remaining_tokens=max(0, tpm_limit - (used_tokens + requested_tokens)),
            retry_after_seconds=0.0,
            reason=None,
        )

    def reset(self) -> None:
        """Clear all tracked rate-limit windows."""
        self._requests.clear()
        self._tokens.clear()
