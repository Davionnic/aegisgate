"""Shared FastAPI dependencies for DB sessions, GatewayService, and Bearer token parsing."""

from __future__ import annotations

from collections.abc import AsyncIterator
from hmac import compare_digest

from fastapi import Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from aegisgate.config import Settings
from aegisgate.core.gateway import GatewayService

_admin_bearer = HTTPBearer(auto_error=False, scheme_name="ControlPlaneBearer")


def require_admin(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_admin_bearer),
) -> None:
    """Protect control-plane operations independently of virtual gateway keys."""
    settings: Settings = request.app.state.settings
    if not settings.require_admin_auth:
        return
    if credentials is None or not compare_digest(
        credentials.credentials.encode("utf-8"), settings.admin_api_key.encode("utf-8")
    ):
        raise HTTPException(
            status_code=401, detail="Control-plane administrator token required",
            headers={"WWW-Authenticate": "Bearer"},
        )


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
