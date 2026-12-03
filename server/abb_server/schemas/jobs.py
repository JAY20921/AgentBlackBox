from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# Job types that runners (agent-side processes) execute. Server-side types run in the worker.
RunnerJobType = Literal["replay", "branch"]


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID | None
    type: str
    payload: dict[str, Any]
    status: str
    attempts: int
    max_attempts: int
    locked_by: str | None
    run_after: dt.datetime
    result: dict[str, Any] | None
    error: str | None
    created_at: dt.datetime
    updated_at: dt.datetime


def _default_types() -> list[RunnerJobType]:
    return ["replay"]


class JobClaim(BaseModel):
    types: list[RunnerJobType] = Field(default_factory=_default_types, min_length=1)
    worker_id: str = Field(min_length=1, max_length=200)
    lease_seconds: int = Field(600, ge=10, le=3600)


class JobComplete(BaseModel):
    result: dict[str, Any] = Field(default_factory=dict)


class JobFail(BaseModel):
    error: str = Field(max_length=10_000)
    retry: bool = True
