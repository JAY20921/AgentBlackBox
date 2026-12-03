from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, status

from abb_server.deps import SessionDep
from abb_server.models import Run
from abb_server.schemas.jobs import JobOut
from abb_server.schemas.replay import (
    CassetteOut,
    DivergenceBrief,
    DivergenceOut,
    ReplayItem,
    ReplayList,
    ReplayRequest,
)
from abb_server.schemas.runs import RunSummary
from abb_server.services.replay import (
    ReplayNotReadyError,
    build_cassette,
    divergence_for,
    list_replays,
    request_replay,
)

router = APIRouter(prefix="/v1/runs", tags=["replay"])


async def _run_or_404(session: SessionDep, run_id: uuid.UUID) -> Run:
    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    return run


@router.post(
    "/{run_id}/replay",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue a replay of a run (picked up by `abb runner`)",
)
async def post_replay(run_id: uuid.UUID, body: ReplayRequest, session: SessionDep) -> JobOut:
    run = await _run_or_404(session, run_id)
    job = await request_replay(session, run, mode=body.mode, on_miss=body.on_miss)
    return JobOut.model_validate(job)


@router.get(
    "/{run_id}/cassette",
    response_model=CassetteOut,
    summary="The run's recorded LLM and tool calls, for replay",
)
async def get_cassette(run_id: uuid.UUID, session: SessionDep) -> CassetteOut:
    run = await _run_or_404(session, run_id)
    return CassetteOut.model_validate(await build_cassette(session, run))


@router.get("/{run_id}/replays", response_model=ReplayList, summary="Replays of a run")
async def get_replays(run_id: uuid.UUID, session: SessionDep) -> ReplayList:
    await _run_or_404(session, run_id)
    replays, jobs = await list_replays(session, run_id)
    return ReplayList(
        items=[
            ReplayItem(
                run=RunSummary.model_validate(run),
                report=DivergenceBrief.model_validate(report) if report else None,
            )
            for run, report in replays
        ],
        jobs=[JobOut.model_validate(j) for j in jobs],
    )


@router.get(
    "/{run_id}/divergence",
    response_model=DivergenceOut,
    summary="How a replay run differs from its original",
    responses={409: {"description": "The replay run has not finished"}},
)
async def get_divergence(run_id: uuid.UUID, session: SessionDep) -> DivergenceOut:
    run = await _run_or_404(session, run_id)
    if run.replay_of is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This run is not a replay")
    try:
        report = await divergence_for(session, run)
    except ReplayNotReadyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return DivergenceOut.model_validate(report)
