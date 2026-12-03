from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Response, status

from abb_server.auth import AuthenticatedProject
from abb_server.deps import SessionDep
from abb_server.models import Job, JobType
from abb_server.schemas.jobs import JobClaim, JobComplete, JobFail, JobOut
from abb_server.services import jobs
from abb_server.services.replay import finish_replay_job

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])


@router.post(
    "/claim",
    response_model=JobOut,
    summary="Claim the next job for a runner (API key required)",
    responses={204: {"description": "No job is available"}},
)
async def post_claim(
    body: JobClaim, project: AuthenticatedProject, session: SessionDep
) -> JobOut | Response:
    job = await jobs.claim(
        session,
        project_id=project.id,
        types=body.types,
        worker_id=body.worker_id,
        lease_seconds=body.lease_seconds,
    )
    if job is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return JobOut.model_validate(job)


@router.get("/{job_id}", response_model=JobOut, summary="A job's status and result")
async def get_job(job_id: uuid.UUID, session: SessionDep) -> JobOut:
    job = await jobs.get_job(session, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return JobOut.model_validate(job)


async def _owned_job(session: SessionDep, job_id: uuid.UUID, project_id: uuid.UUID) -> Job:
    job = await jobs.get_job(session, job_id, project_id=project_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return job


@router.post("/{job_id}/complete", response_model=JobOut, summary="Report a job as done")
async def post_complete(
    job_id: uuid.UUID, body: JobComplete, project: AuthenticatedProject, session: SessionDep
) -> JobOut:
    job = await _owned_job(session, job_id, project.id)
    try:
        if job.type == JobType.REPLAY.value:
            job = await finish_replay_job(session, job, body.result)
        else:
            job = await jobs.complete(session, job, body.result)
            await session.commit()
    except jobs.JobStateError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return JobOut.model_validate(job)


@router.post("/{job_id}/fail", response_model=JobOut, summary="Report a job as failed")
async def post_fail(
    job_id: uuid.UUID, body: JobFail, project: AuthenticatedProject, session: SessionDep
) -> JobOut:
    job = await _owned_job(session, job_id, project.id)
    try:
        job = await jobs.fail(session, job, body.error, retry=body.retry)
    except jobs.JobStateError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return JobOut.model_validate(job)
