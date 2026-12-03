"""FastAPI dependencies."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from abb_server.models import Project


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def project_or_404(session: AsyncSession, ref: str) -> Project:
    """Resolve a project slug or id, or raise 404."""
    from abb_server.services.projects import get_project

    project = await get_project(session, ref)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Project {ref!r} not found")
    return project
