"""Pytest fixtures providing isolated async databases and ASGI test clients."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from aegisgate.config import Settings
from aegisgate.main import create_app


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    """Build isolated Settings backed by a temporary per-test SQLite database."""
    db_file = tmp_path / "test_aegisgate.db"
    return Settings(
        env="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        auto_seed=True,
        openai_api_key=None,
        groq_api_key=None,
        anthropic_api_key=None,
        gemini_api_key=None,
    )


@pytest_asyncio.fixture()
async def async_client(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """Yield an httpx.AsyncClient connected to a freshly seeded AegisGate ASGI app."""
    app = create_app(test_settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test.aegisgate.local",
        ) as client:
            yield client
