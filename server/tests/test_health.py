from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from abb_server import __version__
from abb_server.config import Settings
from abb_server.main import create_app


async def test_healthz(client: AsyncClient) -> None:
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


async def test_readyz_with_migrated_database(client: AsyncClient) -> None:
    resp = await client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": True, "pgvector": True}


async def test_readyz_reports_unavailable_database() -> None:
    # Port 1 is never a Postgres server, so the connection fails fast.
    settings = Settings(env="test", database_url="postgresql+asyncpg://x:y@127.0.0.1:1/none")
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac,
    ):
        resp = await ac.get("/readyz")
    assert resp.status_code == 503
    assert resp.json() == {"status": "unavailable", "database": False, "pgvector": False}


async def test_openapi_schema_is_served(client: AsyncClient) -> None:
    resp = await client.get("/openapi.json")
    assert resp.status_code == 200
    assert resp.json()["info"]["title"] == "AgentBlackBox API"
