"""HMAC-SHA256 webhook signing, verification, and best-effort async dispatching."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

import httpx


def sign_webhook_payload(secret: str, payload_bytes: bytes) -> str:
    """Compute an `sha256=<hex>` HMAC signature over raw webhook payload bytes."""
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(secret: str, payload_bytes: bytes, signature: str) -> bool:
    """Verify an incoming `sha256=<hex>` HMAC signature in constant time."""
    if not secret or not signature:
        return False
    expected = sign_webhook_payload(secret, payload_bytes)
    return hmac.compare_digest(expected, signature)


@dataclass(slots=True)
class DispatchedWebhookEvent:
    """In-memory record of an attempted webhook delivery."""

    url: str
    event_type: str
    payload: dict[str, Any]
    signature: str
    delivered: bool
    status_code: int | None = None
    error: str | None = None


class WebhookDispatcher:
    """Best-effort async HMAC-signed webhook dispatcher with in-memory event recording."""

    def __init__(self, timeout_seconds: float = 3.0, deliver_http: bool = True) -> None:
        self.timeout_seconds = timeout_seconds
        self.deliver_http = deliver_http
        self.dispatched_events: list[DispatchedWebhookEvent] = []

    async def dispatch(
        self,
        url: str,
        secret: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> DispatchedWebhookEvent:
        """Sign and dispatch a webhook event, never raising on network failure."""
        envelope = {"event": event_type, "data": payload}
        payload_bytes = json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")
        signature = sign_webhook_payload(secret, payload_bytes)

        delivered = False
        status_code: int | None = None
        error: str | None = None

        if self.deliver_http:
            headers = {
                "Content-Type": "application/json",
                "X-AegisGate-Event": event_type,
                "X-AegisGate-Signature": signature,
            }
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(url, content=payload_bytes, headers=headers)
                status_code = response.status_code
                delivered = 200 <= response.status_code < 300
                if not delivered:
                    error = f"HTTP {response.status_code}"
            except Exception as exc:
                error = str(exc)

        record = DispatchedWebhookEvent(
            url=url,
            event_type=event_type,
            payload=payload,
            signature=signature,
            delivered=delivered,
            status_code=status_code,
            error=error,
        )
        self.dispatched_events.append(record)
        return record

    def clear_history(self) -> None:
        """Clear recorded dispatched webhook events."""
        self.dispatched_events.clear()
