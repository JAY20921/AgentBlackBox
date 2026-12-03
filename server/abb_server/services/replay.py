"""Replay orchestration: cassettes for runners, replay jobs, and divergence reports."""

from __future__ import annotations

import contextlib
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from abb_server.models import DivergenceReport, Job, JobType, ReplayMode, Run, RunStatus, Step
from abb_server.services import jobs
from abb_server.services.divergence import StepView, compute_divergence
from agentblackbox import semconv as sc
from agentblackbox.cassette import Cassette, entry_from_step


class ReplayNotReadyError(Exception):
    """The replay run has not finished (or its original is gone), so it cannot be compared."""


async def _steps(session: AsyncSession, run_id: uuid.UUID) -> list[Step]:
    return list(
        (
            await session.scalars(
                select(Step).where(Step.run_id == run_id).order_by(Step.seq, Step.started_at)
            )
        ).all()
    )


async def build_cassette(session: AsyncSession, run: Run) -> dict[str, Any]:
    """The run's recorded LLM and tool calls in the SDK cassette format."""
    entries = []
    for step in await _steps(session, run.id):
        entry = entry_from_step(
            seq=step.seq,
            kind=step.kind,
            attributes=step.attributes,
            tool_arguments=step.input,
            tool_result=step.output,
            error=step.error,
        )
        if entry is not None:
            entries.append(entry)
    cassette = Cassette(
        entries=entries,
        run_id=str(run.id),
        trace_id=run.trace_id,
        name=run.name,
        input=run.input,
        output=run.output,
    )
    return cassette.to_dict()


async def request_replay(session: AsyncSession, run: Run, *, mode: str, on_miss: str) -> Job:
    job = await jobs.enqueue(
        session,
        project_id=run.project_id,
        type=JobType.REPLAY.value,
        payload={"run_id": str(run.id), "mode": mode, "on_miss": on_miss},
    )
    await session.commit()
    return job


def step_view(step: Step) -> StepView:
    error_type = None
    if step.error:
        error_type = str(step.error.get("type") or "error")
    return StepView(
        seq=step.seq,
        kind=step.kind,
        name=step.name
        if step.kind == "chat"
        else str(step.attributes.get(sc.GEN_AI_TOOL_NAME) or step.name),
        input=step.input,
        output=step.output,
        error_type=error_type,
        cache_key=step.cache_key,
    )


def _totals(run: Run) -> dict[str, Any]:
    return {
        "status": run.status,
        "step_count": run.step_count,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "cost_usd": run.cost_usd,
        "latency_ms": run.latency_ms,
    }


async def compute_report(
    session: AsyncSession, original: Run, replay_run: Run, *, mode: str
) -> DivergenceReport:
    """Compare ``replay_run`` with ``original`` and store (or replace) the divergence report."""
    original_steps = [step_view(s) for s in await _steps(session, original.id) if s.parent_span_id]
    replay_steps = [step_view(s) for s in await _steps(session, replay_run.id) if s.parent_span_id]
    result = compute_divergence(
        original_steps,
        replay_steps,
        original_output=original.output,
        replay_output=replay_run.output,
    )
    values = {
        "original_run_id": original.id,
        "replay_run_id": replay_run.id,
        "mode": mode if mode in {m.value for m in ReplayMode} else ReplayMode.TOOLS.value,
        "diverged": result.diverged,
        "first_divergence_seq": result.first_seq,
        "kind": result.kind,
        "alignment": result.alignment,
        "summary": {**result.summary, "original": _totals(original), "replay": _totals(replay_run)},
    }
    stmt = pg_insert(DivergenceReport).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["replay_run_id"],
        set_={k: stmt.excluded[k] for k in values if k != "replay_run_id"},
    )
    report_id = await session.scalar(stmt.returning(DivergenceReport.id))
    await session.commit()
    report = await session.get(DivergenceReport, report_id, populate_existing=True)
    assert report is not None
    return report


async def _replay_mode(session: AsyncSession, replay_run: Run) -> str:
    attrs = await session.scalar(
        select(Step.attributes).where(Step.run_id == replay_run.id, Step.parent_span_id.is_(None))
    )
    return str((attrs or {}).get(sc.ABB_REPLAY_MODE) or ReplayMode.TOOLS.value)


async def divergence_for(session: AsyncSession, replay_run: Run) -> DivergenceReport:
    """The stored report for a replay run, computing it the first time. Raises `ReplayNotReadyError`."""
    report = await session.scalar(
        select(DivergenceReport).where(DivergenceReport.replay_run_id == replay_run.id)
    )
    if report is not None:
        return report
    if replay_run.status == RunStatus.RUNNING.value:
        raise ReplayNotReadyError("the replay run has not finished yet")
    original = await session.get(Run, replay_run.replay_of) if replay_run.replay_of else None
    if original is None:
        raise ReplayNotReadyError("the original run no longer exists")
    return await compute_report(
        session, original, replay_run, mode=await _replay_mode(session, replay_run)
    )


async def finish_replay_job(session: AsyncSession, job: Job, result: dict[str, Any]) -> Job:
    """Complete a replay job and, if the replay run has arrived, compute its divergence."""
    extra: dict[str, Any] = {}
    trace_id = result.get("replay_trace_id")
    replay_run = None
    if isinstance(trace_id, str) and job.project_id is not None:
        replay_run = await session.scalar(
            select(Run).where(Run.project_id == job.project_id, Run.trace_id == trace_id)
        )
    original = None
    with contextlib.suppress(ValueError):
        original = await session.get(Run, uuid.UUID(str(job.payload.get("run_id"))))
    if replay_run is not None and original is not None:
        if replay_run.replay_of is None:
            replay_run.replay_of = original.id
        extra["replay_run_id"] = str(replay_run.id)
        if replay_run.status != RunStatus.RUNNING.value:
            report = await compute_report(
                session, original, replay_run, mode=str(job.payload.get("mode") or "tools")
            )
            extra["diverged"] = report.diverged
            extra["first_divergence_seq"] = report.first_divergence_seq
    job = await jobs.complete(session, job, {**result, **extra})
    await session.commit()
    return job


async def list_replays(
    session: AsyncSession, run_id: uuid.UUID
) -> tuple[list[tuple[Run, DivergenceReport | None]], list[Job]]:
    """Replays of a run (newest first) with their reports, plus recent replay jobs."""
    runs = list(
        (
            await session.scalars(
                select(Run).where(Run.replay_of == run_id).order_by(Run.started_at.desc()).limit(50)
            )
        ).all()
    )
    reports: dict[uuid.UUID, DivergenceReport] = {}
    if runs:
        found = await session.scalars(
            select(DivergenceReport).where(DivergenceReport.replay_run_id.in_([r.id for r in runs]))
        )
        reports = {r.replay_run_id: r for r in found.all()}
    recent_jobs = list(
        (
            await session.scalars(
                select(Job)
                .where(
                    Job.type == JobType.REPLAY.value, Job.payload["run_id"].astext == str(run_id)
                )
                .order_by(Job.created_at.desc())
                .limit(20)
            )
        ).all()
    )
    return [(r, reports.get(r.id)) for r in runs], recent_jobs
