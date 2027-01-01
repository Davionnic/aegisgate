"""Control-plane and data-plane credentials must not be interchangeable."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from aegisgate.config import Settings
from aegisgate.main import create_app
from aegisgate.seed import DEMO_API_KEY


@pytest.mark.asyncio
async def test_optional_admin_auth_protects_management_routes(test_settings: Settings) -> None:
    secret = "test-admin-token-for-integration-only-123456789"
    settings = test_settings.model_copy(
        update={"require_admin_auth": True, "admin_api_key": secret}
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test.local"
        ) as client,
    ):
        protected = [
            ("GET", "/api/v1/control-plane/session"),
            ("GET", "/api/v1/tenants"),
            ("POST", "/api/v1/tenants"),
            ("GET", "/api/v1/keys"),
            ("POST", "/api/v1/keys"),
            ("POST", "/api/v1/keys/missing/rotate"),
            ("POST", "/api/v1/keys/missing/toggle"),
            ("GET", "/api/v1/webhooks"),
            ("POST", "/api/v1/webhooks"),
            ("GET", "/api/v1/policies"),
            ("POST", "/api/v1/policies"),
            ("PATCH", "/api/v1/policies/balanced-prod"),
            ("GET", "/api/v1/providers"),
            ("PATCH", "/api/v1/providers/mock/chaos"),
            ("POST", "/api/v1/providers/mock/circuit/trip"),
            ("POST", "/api/v1/providers/mock/circuit/reset"),
            ("GET", "/api/v1/demo-credentials"),
            ("GET", "/api/v1/analytics/overview"),
            ("GET", "/api/v1/traces"),
            ("GET", "/api/v1/traces/missing"),
            ("GET", "/api/v1/cache/stats"),
            ("POST", "/api/v1/cache/flush"),
            ("GET", "/api/v1/events/stream"),
            ("POST", "/api/v1/guardrails/inspect"),
        ]
        for method, path in protected:
            for headers in (
                {},
                {"Authorization": f"Bearer {DEMO_API_KEY}"},
                {"Authorization": f"Basic {secret}"},
            ):
                response = await client.request(method, path, headers=headers)
                assert response.status_code == 401, (method, path, response.text)
                assert response.headers["WWW-Authenticate"] == "Bearer"
                assert secret not in response.text

        admin = {"Authorization": f"Bearer {secret}"}
        auth = await client.get("/api/v1/control-plane/session", headers=admin)
        assert auth.json() == {"authenticated": True, "auth_required": True}
        assert (await client.get("/api/v1/traces", headers=admin)).status_code == 200
        tenant = await client.post(
            "/api/v1/tenants",
            headers=admin,
            json={
                "name": "Protected Tenant",
                "slug": "protected-tenant",
                "monthly_budget_usd": 10,
            },
        )
        assert tenant.status_code == 201
        keys = await client.post(
            "/api/v1/keys",
            headers=admin,
            json={
                "tenant_id": tenant.json()["id"],
                "name": "Protected key",
                "scopes": ["chat"],
                "default_policy_slug": "balanced-prod",
            },
        )
        assert keys.status_code == 201
        payload = {
            "model": "aegis-balanced",
            "messages": [{"role": "user", "content": "Hello"}],
        }
        assert (
            await client.post("/v1/chat/completions", headers=admin, json=payload)
        ).status_code == 401
        virtual = {"Authorization": f"Bearer {keys.json()['raw_key']}"}
        assert (
            await client.post("/v1/chat/completions", headers=virtual, json=payload)
        ).status_code == 200
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/v1/models")).status_code == 200


@pytest.mark.asyncio
async def test_authorized_telemetry_stream_delivers_first_frame(test_settings: Settings) -> None:
    secret = "test-admin-token-for-integration-only-123456789"
    settings = test_settings.model_copy(
        update={"require_admin_auth": True, "admin_api_key": secret}
    )
    app = create_app(settings)
    frame = {"trace_id": "synthetic-protected-trace", "provider": "mock"}
    async with app.router.lifespan_context(app):
        app.state.gateway.event_bus.publish(frame)
        # A real ASGI request, disconnected after its first SSE body. HTTPX's
        # buffered ASGI transport would otherwise wait forever on the live feed.
        disconnected = asyncio.Event()
        messages: list[dict] = []
        request_started = False

        async def receive() -> dict:
            nonlocal request_started
            if not request_started:
                request_started = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            messages.append(message)
            if message["type"] == "http.response.body" and message.get("body"):
                disconnected.set()

        await asyncio.wait_for(
            app(
                {
                    "type": "http",
                    "asgi": {"version": "3.0", "spec_version": "2.3"},
                    "http_version": "1.1",
                    "method": "GET",
                    "scheme": "http",
                    "path": "/api/v1/events/stream",
                    "root_path": "",
                    "query_string": b"",
                    "headers": [(b"authorization", f"Bearer {secret}".encode())],
                    "client": ("127.0.0.1", 12345),
                    "server": ("test.local", 80),
                },
                receive,
                send,
            ),
            timeout=3,
        )

        assert messages[0]["status"] == 200
        assert b"text/event-stream" in dict(messages[0]["headers"])[b"content-type"]
        first_frame = next(m["body"] for m in messages if m.get("body"))
        assert first_frame.startswith(b"data: ") and first_frame.endswith(b"\n\n")
        assert json.loads(first_frame.removeprefix(b"data: ")) == frame


@pytest.mark.asyncio
async def test_local_demo_remains_open(async_client: httpx.AsyncClient) -> None:
    result = await async_client.get("/api/v1/control-plane/session")
    assert result.json() == {"authenticated": True, "auth_required": False}
    assert (await async_client.get("/api/v1/tenants")).status_code == 200


@pytest.mark.parametrize("secret", ["", "ag_admin_dev_secret", DEMO_API_KEY])
def test_rejects_insecure_secret_when_auth_is_enabled(test_settings: Settings, secret: str) -> None:
    with pytest.raises(ValueError, match="requires a strong ASCII administrator token"):
        create_app(
            test_settings.model_copy(update={"require_admin_auth": True, "admin_api_key": secret})
        )
