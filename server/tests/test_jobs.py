"""The Postgres job queue: claiming, leases, retries, and the runner-facing endpoints."""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from abb_server.config import Settings
from abb_server.db import make_engine, make_sessionmaker
from abb_server.models import Job
from abb_server.services import jobs
from abb_test_helpers import TestProject


@pytest.fixture
async def sessions(settings: Settings) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(settings.database_url)
    try:
        yield make_sessionmaker(engine)
    finally:
        await engine.dispose()


async def enqueue(
    maker: async_sessionmaker[AsyncSession], project: TestProject, n: int = 1
) -> list[uuid.UUID]:
    ids = []
    async with maker() as session:
        for i in range(n):
            job = await jobs.enqueue(
                session, project_id=uuid.UUID(project.id), type="replay", payload={"i": i}
            )
            ids.append(job.id)
        await session.commit()
    return ids


async def claim(
    maker: async_sessionmaker[AsyncSession],
    project: TestProject,
    worker: str = "w",
    lease: int = 60,
) -> Job | None:
    async with maker() as session:
        return await jobs.claim(
            session,
            project_id=uuid.UUID(project.id),
            types=["replay"],
            worker_id=worker,
            lease_seconds=lease,
        )


async def test_claims_oldest_first_and_only_once(
    client: AsyncClient, project: TestProject, sessions: async_sessionmaker[AsyncSession]
) -> None:
    ids = await enqueue(sessions, project, 3)
    first = await claim(sessions, project)
    assert first is not None
    assert first.id == ids[0]
    assert (first.status, first.attempts, first.locked_by) == ("running", 1, "w")
    claimed = await asyncio.gather(*(claim(sessions, project, f"w{i}") for i in range(4)))
    got = sorted(j.id for j in claimed if j is not None)
    assert got == sorted(ids[1:])  # SKIP LOCKED: concurrent claimers never share a job
    assert await claim(sessions, project) is None


async def test_projects_and_types_are_isolated(
    client: AsyncClient, project: TestProject, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await enqueue(sessions, project)
    other = TestProject(slug="x", id=str(uuid.uuid4()), key="")
    assert await claim(sessions, other) is None
    async with sessions() as session:
        assert (
            await jobs.claim(
                session,
                project_id=uuid.UUID(project.id),
                types=["branch"],
                worker_id="w",
                lease_seconds=60,
            )
            is None
        )


async def test_expired_leases_are_reclaimed_until_attempts_run_out(
    client: AsyncClient, project: TestProject, sessions: async_sessionmaker[AsyncSession]
) -> None:
    (job_id,) = await enqueue(sessions, project)

    async def expire() -> None:
        async with sessions() as session:
            await session.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(run_after=dt.datetime.now(dt.UTC) - dt.timedelta(seconds=1))
            )
            await session.commit()

    for attempt in (1, 2, 3):
        job = await claim(sessions, project, f"w{attempt}")
        assert job is not None
        assert job.attempts == attempt
        assert await claim(sessions, project) is None  # leased
        await expire()
    assert await claim(sessions, project) is None
    async with sessions() as session:
        dead = await jobs.get_job(session, job_id)
        assert dead is not None
        assert dead.status == "failed"
        assert "lease expired" in (dead.error or "")


async def test_fail_retries_with_backoff_then_gives_up(
    client: AsyncClient, project: TestProject, sessions: async_sessionmaker[AsyncSession]
) -> None:
    (job_id,) = await enqueue(sessions, project)
    async with sessions() as session:
        job = await jobs.claim(
            session,
            project_id=uuid.UUID(project.id),
            types=["replay"],
            worker_id="w",
            lease_seconds=60,
        )
        assert job is not None
        job = await jobs.fail(session, job, "flaky", retry=True)
        await session.commit()
        assert job.status == "queued"
        assert job.run_after > dt.datetime.now(dt.UTC)
        with pytest.raises(jobs.JobStateError):
            await jobs.complete(session, job, {})
    assert await claim(sessions, project) is None  # backing off
    assert jobs.retry_delay(1) == dt.timedelta(seconds=5)
    assert jobs.retry_delay(3) == dt.timedelta(seconds=20)
    assert jobs.retry_delay(50) == dt.timedelta(seconds=300)

    async with sessions() as session:
        job = await jobs.get_job(session, job_id)
        assert job is not None
        job.status, job.attempts = "running", job.max_attempts
        job = await jobs.fail(session, job, "still flaky", retry=True)
        assert job.status == "failed"


async def test_job_endpoints(client: AsyncClient, project: TestProject) -> None:
    run = await client.post(
        "/v1/traces",
        headers=project.auth,
        json={
            "spans": [
                {
                    "trace_id": "t-jobs",
                    "span_id": "root",
                    "name": "r",
                    "kind": "invoke_agent",
                    "start_time": "2026-01-01T00:00:00Z",
                    "end_time": "2026-01-01T00:00:01Z",
                    "status": "ok",
                }
            ]
        },
    )
    (run_id,) = run.json()["run_ids"]
    claim_body = {"worker_id": "w1", "lease_seconds": 30}

    assert (await client.post("/v1/jobs/claim", json=claim_body)).status_code == 401
    assert (
        await client.post("/v1/jobs/claim", json=claim_body, headers=project.auth)
    ).status_code == 204

    queued = await client.post(f"/v1/runs/{run_id}/replay", json={"mode": "full"})
    assert queued.status_code == 202
    job = queued.json()
    assert job["payload"] == {"run_id": run_id, "mode": "full", "on_miss": "strict"}
    assert (await client.get(f"/v1/jobs/{job['id']}")).json()["status"] == "queued"
    assert (await client.get(f"/v1/jobs/{uuid.uuid4()}")).status_code == 404

    claimed = await client.post("/v1/jobs/claim", json=claim_body, headers=project.auth)
    assert claimed.json()["id"] == job["id"]
    failed = await client.post(
        f"/v1/jobs/{job['id']}/fail", json={"error": "boom", "retry": False}, headers=project.auth
    )
    assert failed.json()["status"] == "failed"
    again = await client.post(
        f"/v1/jobs/{job['id']}/complete", json={"result": {}}, headers=project.auth
    )
    assert again.status_code == 409
    again = await client.post(
        f"/v1/jobs/{job['id']}/fail", json={"error": "x"}, headers=project.auth
    )
    assert again.status_code == 409

    other = await client.post(
        "/v1/projects", json={"name": "Other", "slug": f"o-{uuid.uuid4().hex[:8]}"}
    )
    key = (
        await client.post(f"/v1/projects/{other.json()['slug']}/api-keys", json={"name": "k"})
    ).json()["key"]
    foreign = await client.post(
        f"/v1/jobs/{job['id']}/complete",
        json={"result": {}},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert foreign.status_code == 404

    bad = await client.post(
        "/v1/jobs/claim", json={**claim_body, "types": ["embed"]}, headers=project.auth
    )
    assert bad.status_code == 422
    assert (await client.post(f"/v1/runs/{run_id}/replay", json={"mode": "x"})).status_code == 422
    assert (await client.post(f"/v1/runs/{uuid.uuid4()}/replay", json={})).status_code == 404
