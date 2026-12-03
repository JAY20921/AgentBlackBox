from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from abb_server.deps import SessionDep, project_or_404
from abb_server.schemas.runs import RunDetail, RunFacets, RunList, RunSummary, StepOut
from abb_server.services.projects import DEFAULT_PROJECT_SLUG
from abb_server.services.runs import (
    HIDDEN_STEP_ATTRS,
    RunFilters,
    SortKey,
    get_run_with_steps,
    list_runs,
    run_facets,
)

router = APIRouter(prefix="/v1/runs", tags=["runs"])

ProjectQuery = Annotated[str, Query(description="Project slug or id")]


@router.get("", response_model=RunList, summary="List runs with filters")
async def get_runs(
    session: SessionDep,
    project: ProjectQuery = DEFAULT_PROJECT_SLUG,
    status_: Annotated[list[str] | None, Query(alias="status")] = None,
    outcome: Annotated[list[str] | None, Query()] = None,
    model: Annotated[list[str] | None, Query()] = None,
    tag: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    min_cost: Annotated[float | None, Query(ge=0)] = None,
    max_cost: Annotated[float | None, Query(ge=0)] = None,
    since: dt.datetime | None = None,
    until: dt.datetime | None = None,
    sort: SortKey = "started_at",
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RunList:
    proj = await project_or_404(session, project)
    filters = RunFilters(
        status=status_ or (),
        outcome=outcome or (),
        model=model or (),
        tag=tag,
        q=q,
        min_cost=min_cost,
        max_cost=max_cost,
        since=since,
        until=until,
        sort=sort,
        desc=order == "desc",
        limit=limit,
        offset=offset,
    )
    runs, total = await list_runs(session, proj.id, filters)
    return RunList(
        items=[RunSummary.model_validate(r) for r in runs], total=total, limit=limit, offset=offset
    )


@router.get("/facets", response_model=RunFacets, summary="Distinct values for run filters")
async def get_facets(
    session: SessionDep, project: ProjectQuery = DEFAULT_PROJECT_SLUG
) -> RunFacets:
    proj = await project_or_404(session, project)
    return RunFacets.model_validate(await run_facets(session, proj.id))


@router.get("/{run_id}", response_model=RunDetail, summary="A run with all of its steps")
async def get_run(run_id: uuid.UUID, session: SessionDep) -> RunDetail:
    found = await get_run_with_steps(session, run_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    run, steps, reason = found
    step_models = []
    for step in steps:
        out = StepOut.model_validate(step)
        out.attributes = {k: v for k, v in out.attributes.items() if k not in HIDDEN_STEP_ATTRS}
        step_models.append(out)
    summary = RunSummary.model_validate(run)
    return RunDetail(
        **summary.model_dump(),
        input=run.input,
        output=run.output,
        meta=run.meta,
        outcome_reason=reason,
        steps=step_models,
    )
