"""Run queries: filtered listing, facets, detail."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from abb_server.models import Label, Run, Step
from agentblackbox import semconv as sc

SortKey = Literal["started_at", "cost_usd", "latency_ms", "step_count"]

# Raw provider payloads are kept for replay but are not sent to the UI.
HIDDEN_STEP_ATTRS = frozenset({sc.ABB_LLM_REQUEST, sc.ABB_LLM_RESPONSE})


@dataclass
class RunFilters:
    status: Sequence[str] = ()
    outcome: Sequence[str] = ()
    model: Sequence[str] = ()
    tag: str | None = None
    q: str | None = None
    min_cost: float | None = None
    max_cost: float | None = None
    since: dt.datetime | None = None
    until: dt.datetime | None = None
    sort: SortKey = "started_at"
    desc: bool = True
    limit: int = 50
    offset: int = 0


def _apply_filters[S: Select[Any]](stmt: S, project_id: uuid.UUID, f: RunFilters) -> S:
    stmt = stmt.where(Run.project_id == project_id)
    if f.status:
        stmt = stmt.where(Run.status.in_(f.status))
    if f.outcome:
        stmt = stmt.where(Run.outcome.in_(f.outcome))
    if f.model:
        stmt = stmt.where(Run.model_primary.in_(f.model))
    if f.tag:
        stmt = stmt.where(Run.tags.contains([f.tag]))  # `@>` uses the GIN index
    if f.q:
        pattern = f"%{f.q}%"
        stmt = stmt.where(or_(Run.name.ilike(pattern), Run.trace_id.ilike(pattern)))
    if f.min_cost is not None:
        stmt = stmt.where(Run.cost_usd >= f.min_cost)
    if f.max_cost is not None:
        stmt = stmt.where(Run.cost_usd <= f.max_cost)
    if f.since is not None:
        stmt = stmt.where(Run.started_at >= f.since)
    if f.until is not None:
        stmt = stmt.where(Run.started_at <= f.until)
    return stmt


async def list_runs(
    session: AsyncSession, project_id: uuid.UUID, f: RunFilters
) -> tuple[list[Run], int]:
    total = await session.scalar(
        _apply_filters(select(func.count()).select_from(Run), project_id, f)
    )
    column = getattr(Run, f.sort)
    order = column.desc().nulls_last() if f.desc else column.asc().nulls_first()
    stmt = (
        _apply_filters(select(Run), project_id, f)
        .order_by(order, Run.id)
        .limit(f.limit)
        .offset(f.offset)
    )
    runs = list((await session.scalars(stmt)).all())
    return runs, int(total or 0)


async def run_facets(session: AsyncSession, project_id: uuid.UUID) -> dict[str, object]:
    in_project = Run.project_id == project_id
    models = (
        await session.scalars(
            select(Run.model_primary).where(in_project, Run.model_primary.is_not(None)).distinct()
        )
    ).all()
    tags = (await session.scalars(select(func.unnest(Run.tags)).where(in_project).distinct())).all()
    status_rows = await session.execute(
        select(Run.status, func.count()).where(in_project).group_by(Run.status)
    )
    outcome_rows = await session.execute(
        select(Run.outcome, func.count()).where(in_project).group_by(Run.outcome)
    )
    status_counts = {value: count for value, count in status_rows.all()}
    outcome_counts = {value: count for value, count in outcome_rows.all()}
    return {
        "models": sorted(m for m in models if m),
        "tags": sorted(tags),
        "status_counts": status_counts,
        "outcome_counts": outcome_counts,
    }


async def get_run_with_steps(
    session: AsyncSession, run_id: uuid.UUID
) -> tuple[Run, list[Step], str | None] | None:
    run = await session.get(Run, run_id)
    if run is None:
        return None
    steps = list(
        (
            await session.scalars(
                select(Step).where(Step.run_id == run_id).order_by(Step.seq, Step.started_at)
            )
        ).all()
    )
    reason = None
    if run.outcome_source is not None:
        reason = await session.scalar(
            select(Label.reason)
            .where(Label.run_id == run_id, Label.source == run.outcome_source)
            .order_by(Label.created_at.desc())
            .limit(1)
        )
    return run, steps, reason
