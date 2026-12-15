"""FastAPI application factory and lifespan manager for AegisGate."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from aegisgate import __version__
from aegisgate.api.routes_guardrails import router as guardrails_router
from aegisgate.api.routes_policies import router as policies_router
from aegisgate.api.routes_telemetry import router as telemetry_router
from aegisgate.api.routes_tenants import router as tenants_router
from aegisgate.api.v1_openai import router as openai_router
from aegisgate.config import Settings, get_settings
from aegisgate.core.gateway import GatewayService
from aegisgate.db.session import create_engine_and_sessionmaker, init_db
from aegisgate.seed import seed_demo_data


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a configured AegisGate FastAPI application instance."""
    resolved_settings = settings or get_settings()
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

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "aegisgate", "version": __version__}

    app.include_router(openai_router)
    app.include_router(tenants_router)
    app.include_router(policies_router)
    app.include_router(telemetry_router)
    app.include_router(guardrails_router)

    return app


app = create_app()
