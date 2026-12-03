from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from abb_server.auth import new_api_key_row
from abb_server.deps import SessionDep, project_or_404
from abb_server.models import ApiKey, Project, Run
from abb_server.schemas.projects import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    ProjectCreate,
    ProjectOut,
)
from abb_server.services.projects import slugify

router = APIRouter(prefix="/v1", tags=["projects"])


@router.get("/projects", response_model=list[ProjectOut])
async def list_projects(session: SessionDep) -> list[ProjectOut]:
    run_counts = select(Run.project_id, func.count().label("n")).group_by(Run.project_id).subquery()
    rows = (
        await session.execute(
            select(Project, func.coalesce(run_counts.c.n, 0))
            .outerjoin(run_counts, run_counts.c.project_id == Project.id)
            .order_by(Project.created_at)
        )
    ).all()
    return [ProjectOut.model_validate(p).model_copy(update={"run_count": n}) for p, n in rows]


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(body: ProjectCreate, session: SessionDep) -> ProjectOut:
    project = Project(name=body.name, slug=body.slug or slugify(body.name))
    session.add(project)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Project slug {project.slug!r} already exists"
        ) from exc
    return ProjectOut.model_validate(project)


@router.get("/projects/{project_ref}/api-keys", response_model=list[ApiKeyOut])
async def list_api_keys(project_ref: str, session: SessionDep) -> list[ApiKeyOut]:
    project = await project_or_404(session, project_ref)
    keys = await session.scalars(
        select(ApiKey).where(ApiKey.project_id == project.id).order_by(ApiKey.created_at)
    )
    return [ApiKeyOut.model_validate(k) for k in keys]


@router.post(
    "/projects/{project_ref}/api-keys",
    response_model=ApiKeyCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Create an API key (the plaintext key is returned only once)",
)
async def create_api_key(
    project_ref: str, body: ApiKeyCreate, session: SessionDep
) -> ApiKeyCreated:
    project = await project_or_404(session, project_ref)
    row, plaintext = new_api_key_row(project.id, body.name)
    session.add(row)
    await session.commit()
    return ApiKeyCreated(**ApiKeyOut.model_validate(row).model_dump(), key=plaintext)


@router.post("/api-keys/{key_id}/revoke", response_model=ApiKeyOut)
async def revoke_api_key(key_id: uuid.UUID, session: SessionDep) -> ApiKeyOut:
    key = await session.get(ApiKey, key_id)
    if key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
    if key.revoked_at is None:
        key.revoked_at = dt.datetime.now(dt.UTC)
        await session.commit()
    return ApiKeyOut.model_validate(key)
