from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict


class RunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    trace_id: str
    name: str | None
    status: str
    outcome: str
    outcome_source: str | None
    model_primary: str | None
    started_at: dt.datetime
    ended_at: dt.datetime | None
    latency_ms: int | None
    input_tokens: int
    output_tokens: int
    cost_usd: float
    step_count: int
    tags: list[str]
    replay_of: uuid.UUID | None
    branch_id: uuid.UUID | None


class RunList(BaseModel):
    items: list[RunSummary]
    total: int
    limit: int
    offset: int


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    span_id: str
    parent_span_id: str | None
    seq: int
    kind: str
    name: str
    model: str | None
    provider: str | None
    params: dict[str, Any] | None
    input: Any
    output: Any
    tool_call_id: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    started_at: dt.datetime
    ended_at: dt.datetime | None
    latency_ms: int | None
    error: dict[str, Any] | None
    attributes: dict[str, Any]


class RunDetail(RunSummary):
    input: Any
    output: Any
    meta: dict[str, Any]
    outcome_reason: str | None = None
    steps: list[StepOut]


class RunFacets(BaseModel):
    models: list[str]
    tags: list[str]
    status_counts: dict[str, int]
    outcome_counts: dict[str, int]
