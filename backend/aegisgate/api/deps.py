"""Shared FastAPI dependencies for DB sessions, GatewayService, and Bearer token parsing."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from aegisgate.core.gateway import GatewayService


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped AsyncSession."""
    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def get_gateway(request: Request) -> GatewayService:
    """Return the application-wide GatewayService instance."""
    gateway: GatewayService = request.app.state.gateway
    return gateway


def extract_bearer_token(authorization: str | None = Header(default=None)) -> str:
    """Parse raw API key from Authorization: Bearer <token> header."""
    if not authorization:
        return ""
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return authorization.strip()
