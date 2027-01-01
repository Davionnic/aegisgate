"""FastAPI application factory and lifespan manager for AegisGate."""

from __future__ import annotations

import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from aegisgate import __version__
from aegisgate.api.deps import require_admin
from aegisgate.api.routes_guardrails import router as guardrails_router
from aegisgate.api.routes_policies import router as policies_router
from aegisgate.api.routes_telemetry import router as telemetry_router
from aegisgate.api.routes_tenants import router as tenants_router
from aegisgate.api.v1_openai import router as openai_router
from aegisgate.config import Settings, get_settings
from aegisgate.core.gateway import GatewayService
from aegisgate.db.session import create_engine_and_sessionmaker, init_db
from aegisgate.seed import DEMO_API_KEY, seed_demo_data


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a configured AegisGate FastAPI application instance."""
    resolved_settings = settings or get_settings()
    if resolved_settings.require_admin_auth:
        key = resolved_settings.admin_api_key
        if (
            len(key) < 32 or key == DEMO_API_KEY or not key.isascii()
            or not key.isprintable() or any(c.isspace() for c in key)
        ):
            raise ValueError(
                "Control-plane authentication requires a strong ASCII administrator token "
                "(32+ characters, no whitespace)"
            )
    engine, session_factory = create_engine_and_sessionmaker(resolved_settings.database_url)
    gateway = GatewayService(settings=resolved_settings, session_factory=session_factory)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await init_db(engine)
        async with session_factory() as session:
            if resolved_settings.auto_seed:
                await seed_demo_data(session)
            await gateway.sync_chaos_from_db(session)
        try:
            yield
        finally:
            await gateway.provider_registry.aclose()
            await engine.dispose()

    app = FastAPI(
        title="AegisGate AI Gateway & Control Plane",
        version=__version__,
        description=(
            "OpenAI-compatible AI Gateway with Two-Tier Semantic Caching, "
            "Reversible PII Token Vault, Circuit-Breaker Failover, and FinOps Quotas."
        ),
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.gateway = gateway

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Aegis-Trace-Id",
            "X-Aegis-Provider",
            "X-Aegis-Cache",
            "X-Aegis-TTFT-Ms",
            "X-Aegis-Failovers",
            "X-Aegis-PII-Redacted",
            "X-Aegis-Cost-USD",
        ],
    )

    def _sanitize_json_value(value: Any) -> Any:
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        if isinstance(value, dict):
            return {k: _sanitize_json_value(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_sanitize_json_value(v) for v in value]
        return value

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # FastAPI's default 422 encoder crashes with ValueError on NaN/Infinity inputs.
        # jsonable_encoder also converts ctx values such as the ValueError raised by a
        # custom validator, which plain JSON encoding cannot serialize.
        safe_errors = _sanitize_json_value(jsonable_encoder(exc.errors()))
        return JSONResponse(status_code=422, content={"detail": safe_errors})

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "aegisgate", "version": __version__}

    admin_deps = [Depends(require_admin)]

    @app.get("/api/v1/control-plane/session", dependencies=admin_deps, tags=["system"])
    async def control_plane_session() -> dict[str, bool]:
        return {"authenticated": True, "auth_required": resolved_settings.require_admin_auth}

    app.include_router(openai_router)
    app.include_router(tenants_router, dependencies=admin_deps)
    app.include_router(policies_router, dependencies=admin_deps)
    app.include_router(telemetry_router, dependencies=admin_deps)
    app.include_router(guardrails_router, dependencies=admin_deps)

    return app


app = create_app()
