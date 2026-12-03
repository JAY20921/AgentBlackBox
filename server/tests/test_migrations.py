"""Migration round-trip tests and a model/migration drift check."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.engine import URL, Connection
from sqlalchemy.ext.asyncio import create_async_engine

from abb_server.migrations import alembic_config
from abb_server.models import Base

EXPECTED_TABLES = set(Base.metadata.tables)


async def _run_sync(url: URL, fn: Callable[[Connection], Any]) -> Any:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return await conn.run_sync(fn)
    finally:
        await engine.dispose()


def _table_names(conn: Connection) -> set[str]:
    return set(inspect(conn).get_table_names())


def _has_vector_extension(conn: Connection) -> bool:
    return bool(conn.scalar(text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")))


def _schema_diff(conn: Connection) -> list[Any]:
    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    return list(compare_metadata(ctx, Base.metadata))


def test_upgrade_creates_all_tables(make_database: Callable[[], URL]) -> None:
    url = make_database()
    command.upgrade(alembic_config(url), "head")

    tables = asyncio.run(_run_sync(url, _table_names))
    assert tables >= EXPECTED_TABLES
    assert asyncio.run(_run_sync(url, _has_vector_extension))


def test_models_match_migrations(make_database: Callable[[], URL]) -> None:
    """Fails if a model changed without a matching migration."""
    url = make_database()
    command.upgrade(alembic_config(url), "head")

    diff = asyncio.run(_run_sync(url, _schema_diff))
    assert diff == []


def test_downgrade_to_base_and_back(make_database: Callable[[], URL]) -> None:
    url = make_database()
    cfg = alembic_config(url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    assert asyncio.run(_run_sync(url, _table_names)) == {"alembic_version"}
    assert not asyncio.run(_run_sync(url, _has_vector_extension))

    command.upgrade(cfg, "head")
    assert asyncio.run(_run_sync(url, _table_names)) >= EXPECTED_TABLES
