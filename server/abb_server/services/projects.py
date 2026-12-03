"""Projects: lookup by slug or id, startup bootstrap."""

from __future__ import annotations

import logging
import re
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from abb_server.auth import hash_api_key, new_api_key_row
from abb_server.models import ApiKey, Project

logger = logging.getLogger("abb_server")

DEFAULT_PROJECT_SLUG = "default"


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:63] or "project"


async def get_project(session: AsyncSession, ref: str) -> Project | None:
    """Find a project by UUID or slug."""
    try:
        project_id = uuid.UUID(ref)
    except ValueError:
        return await session.scalar(select(Project).where(Project.slug == ref))
    return await session.get(Project, project_id)


async def ensure_project(session: AsyncSession, slug: str, name: str) -> Project:
    await session.execute(
        pg_insert(Project)
        .values(slug=slug, name=name)
        .on_conflict_do_nothing(index_elements=["slug"])
    )
    project = await session.scalar(select(Project).where(Project.slug == slug))
    assert project is not None
    return project


async def bootstrap(
    sessionmaker: async_sessionmaker[AsyncSession], bootstrap_api_key: str | None
) -> None:
    """Create the default project and, if configured, register a known API key for it.

    The bootstrap key makes local setups work with zero clicks: put the same value in
    ``ABB_BOOTSTRAP_API_KEY`` (server) and ``ABB_API_KEY`` (SDK).
    """
    async with sessionmaker() as session:
        project = await ensure_project(session, DEFAULT_PROJECT_SLUG, "Default")
        if bootstrap_api_key:
            exists = await session.scalar(
                select(ApiKey.id).where(ApiKey.hashed_key == hash_api_key(bootstrap_api_key))
            )
            if exists is None:
                row, _ = new_api_key_row(project.id, "bootstrap", bootstrap_api_key)
                session.add(row)
        await session.commit()
