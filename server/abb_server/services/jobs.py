"""Postgres-backed job queue.

Jobs are claimed with ``SELECT ... FOR UPDATE SKIP LOCKED``, so concurrent workers never get the
same job. ``run_after`` is the earliest time a job may be claimed: for a queued job, its
(re)try time; for a running job, its lease deadline. A running job whose lease ran out is
claimable again (its worker is presumed dead) until it runs out of attempts.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from abb_server.models import Job, JobStatus

RETRY_BASE_SECONDS = 5
RETRY_MAX_SECONDS = 300


class JobStateError(Exception):
    """The job is not in a state that allows this transition."""


def retry_delay(attempts: int) -> dt.timedelta:
    """Exponential backoff: 5s, 10s, 20s, ... capped at 5 minutes."""
    return dt.timedelta(
        seconds=min(RETRY_BASE_SECONDS * 2 ** max(attempts - 1, 0), RETRY_MAX_SECONDS)
    )


async def enqueue(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    type: str,
    payload: dict[str, Any],
    max_attempts: int = 3,
) -> Job:
    # clock_timestamp(), not now(): jobs enqueued in one transaction keep their order.
    stamp = func.clock_timestamp()
    job = Job(
        project_id=project_id,
        type=type,
        payload=payload,
        max_attempts=max_attempts,
        created_at=stamp,
        run_after=stamp,
    )
    session.add(job)
    await session.flush()
    await session.refresh(job)
    return job


async def claim(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    types: Sequence[str],
    worker_id: str,
    lease_seconds: int,
) -> Job | None:
    """Claim the oldest claimable job of ``types`` in the project, or return ``None``."""
    now = func.now()
    # Expired leases with no attempts left: give up on them.
    await session.execute(
        update(Job)
        .where(
            Job.project_id == project_id,
            Job.status == JobStatus.RUNNING.value,
            Job.run_after <= now,
            Job.attempts >= Job.max_attempts,
        )
        .values(
            status=JobStatus.FAILED.value,
            error="lease expired: the worker stopped responding",
            locked_by=None,
            locked_at=None,
        )
    )
    candidate = (
        select(Job.id)
        .where(
            Job.project_id == project_id,
            Job.type.in_(list(types)),
            Job.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
            Job.run_after <= now,
        )
        .order_by(Job.created_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    job = await session.scalar(
        update(Job)
        .where(Job.id == candidate)
        .values(
            status=JobStatus.RUNNING.value,
            locked_by=worker_id,
            locked_at=now,
            run_after=now + dt.timedelta(seconds=lease_seconds),
            attempts=Job.attempts + 1,
        )
        .returning(Job)
        .execution_options(populate_existing=True)
    )
    await session.commit()
    return job


async def get_job(
    session: AsyncSession, job_id: uuid.UUID, *, project_id: uuid.UUID | None = None
) -> Job | None:
    stmt = select(Job).where(Job.id == job_id)
    if project_id is not None:
        stmt = stmt.where(Job.project_id == project_id)
    return await session.scalar(stmt.execution_options(populate_existing=True))


def _require_running(job: Job) -> None:
    if job.status != JobStatus.RUNNING.value:
        raise JobStateError(f"job is {job.status}, not running")


async def complete(session: AsyncSession, job: Job, result: dict[str, Any]) -> Job:
    _require_running(job)
    job.status = JobStatus.DONE.value
    job.result = result
    job.error = None
    job.locked_by = None
    job.locked_at = None
    await session.flush()
    await session.refresh(job)  # server-side updated_at
    return job


async def fail(session: AsyncSession, job: Job, error: str, *, retry: bool) -> Job:
    """Record a failure. Retryable failures are re-queued with backoff while attempts remain."""
    _require_running(job)
    job.error = error
    job.locked_by = None
    job.locked_at = None
    if retry and job.attempts < job.max_attempts:
        job.status = JobStatus.QUEUED.value
        job.run_after = dt.datetime.now(dt.UTC) + retry_delay(job.attempts)
    else:
        job.status = JobStatus.FAILED.value
    await session.flush()
    await session.refresh(job)  # server-side updated_at
    return job
