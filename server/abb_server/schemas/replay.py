from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from abb_server.schemas.jobs import JobOut
from abb_server.schemas.runs import RunSummary


class ReplayRequest(BaseModel):
    mode: Literal["tools", "full"] = "tools"
    on_miss: Literal["strict", "live", "error"] = "strict"


class CassetteEntryOut(BaseModel):
    seq: int
    kind: str
    name: str
    request: Any
    response: Any
    error: dict[str, Any] | None
    cache_key: str | None


class CassetteOut(BaseModel):
    """Recorded calls of a run, in the SDK's cassette format (`agentblackbox.Cassette`)."""

    version: int
    run_id: str | None
    trace_id: str | None
    name: str | None
    input: Any
    output: Any
    entries: list[CassetteEntryOut]


class AlignmentRow(BaseModel):
    status: Literal["match", "different", "missing", "extra"]
    kind: str | None
    original_seq: int | None
    replay_seq: int | None
    step_kind: str
    name: str | None
    replay_name: str | None
    similarity: float | None
    detail: str | None


class RunTotals(BaseModel):
    status: str
    step_count: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int | None


class DivergenceSummary(BaseModel):
    matched: int
    different: int
    missing: int
    extra: int
    output_match: bool
    output_similarity: float
    first_divergence_index: int | None
    original: RunTotals
    replay: RunTotals


class DivergenceBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_run_id: uuid.UUID
    replay_run_id: uuid.UUID
    mode: str
    diverged: bool
    first_divergence_seq: int | None
    kind: str | None
    summary: DivergenceSummary
    created_at: dt.datetime


class DivergenceOut(DivergenceBrief):
    alignment: list[AlignmentRow]


class ReplayItem(BaseModel):
    run: RunSummary
    report: DivergenceBrief | None


class ReplayList(BaseModel):
    items: list[ReplayItem]
    jobs: list[JobOut]
