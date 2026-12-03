"""Test fixtures backed by a real Postgres + pgvector.

Database source, in order of preference:
1. ``ABB_TEST_DATABASE_URL`` (CI uses a pgvector service container), for example
   ``postgresql://abb:abb@localhost:5432/abb``.
2. An embedded Postgres started with ``pgserver`` (local runs without Docker).

Each test session creates uniquely named databases and drops them afterwards. API tests share
one migrated database, so each test creates its own project for isolation. Shared helpers live
in ``abb_test_helpers.py`` (importable from tests via pytest's ``pythonpath``).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Callable, Iterator

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import URL, make_url

from abb_server.config import Settings
from abb_server.main import create_app
from abb_server.migrations import upgrade_to_head
from abb_test_helpers import BOOTSTRAP_KEY, TestProject


@pytest.fixture(scope="session")
def pg_admin_url() -> Iterator[URL]:
    """URL (plain ``postgresql://`` driver) of a superuser-capable maintenance database."""
    env_url = os.environ.get("ABB_TEST_DATABASE_URL")
    if env_url:
        yield make_url(env_url).set(drivername="postgresql")
        return

    pgserver = pytest.importorskip(
        "pgserver", reason="set ABB_TEST_DATABASE_URL or install pgserver"
    )
    data_dir = tempfile.mkdtemp(prefix="abb-test-pg-")
    server = pgserver.get_server(data_dir, cleanup_mode="stop")
    try:
        yield make_url(server.get_uri())
    finally:
        server.cleanup()
        shutil.rmtree(data_dir, ignore_errors=True)


def _asyncpg_dsn(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin_execute(admin_url: URL, sql: str) -> None:
    conn = await asyncpg.connect(_asyncpg_dsn(admin_url))
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def make_database(pg_admin_url: URL) -> Iterator[Callable[[], URL]]:
    """Factory that creates an empty database and returns its async SQLAlchemy URL."""
    created: list[str] = []

    def _make() -> URL:
        name = f"abb_test_{uuid.uuid4().hex[:12]}"
        asyncio.run(_admin_execute(pg_admin_url, f'CREATE DATABASE "{name}"'))
        created.append(name)
        return pg_admin_url.set(drivername="postgresql+asyncpg", database=name)

    yield _make

    for name in created:
        asyncio.run(_admin_execute(pg_admin_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def migrated_db_url(make_database: Callable[[], URL]) -> URL:
    """A database migrated to head, shared by API tests in the session."""
    url = make_database()
    upgrade_to_head(url)
    return url


@pytest.fixture
def settings(migrated_db_url: URL) -> Settings:
    return Settings(
        env="test",
        database_url=migrated_db_url.render_as_string(hide_password=False),
        bootstrap_api_key=BOOTSTRAP_KEY,
    )


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac,
    ):
        yield ac


@pytest.fixture
async def project(client: AsyncClient) -> TestProject:
    """A fresh project with an API key, so tests sharing the database don't see each other."""
    slug = f"p-{uuid.uuid4().hex[:10]}"
    resp = await client.post("/v1/projects", json={"name": f"Test {slug}", "slug": slug})
    assert resp.status_code == 201, resp.text
    project_id = resp.json()["id"]
    resp = await client.post(f"/v1/projects/{slug}/api-keys", json={"name": "test"})
    assert resp.status_code == 201, resp.text
    return TestProject(slug=slug, id=project_id, key=resp.json()["key"])
