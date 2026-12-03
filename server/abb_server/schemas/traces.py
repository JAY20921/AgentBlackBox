"""Ingest wire format: OTel-GenAI-shaped spans as JSON."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ID_PATTERN = r"^[A-Za-z0-9_\-]{1,64}$"
MAX_SPANS_PER_BATCH = 1000


class SpanIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    trace_id: str = Field(pattern=ID_PATTERN)
    span_id: str = Field(pattern=ID_PATTERN)
    parent_span_id: str | None = Field(default=None, pattern=ID_PATTERN)
    name: str = Field(min_length=1, max_length=500)
    kind: str = "custom"
    start_time: dt.datetime
    end_time: dt.datetime | None = None
    status: Literal["unset", "ok", "error"] = "unset"
    attributes: dict[str, Any] = Field(default_factory=dict)
    error: dict[str, Any] | None = None


class TraceBatch(BaseModel):
    resource: dict[str, Any] = Field(default_factory=dict)
    spans: list[SpanIn] = Field(min_length=1, max_length=MAX_SPANS_PER_BATCH)


class IngestResponse(BaseModel):
    accepted: int = Field(description="Spans stored by this request")
    duplicates: int = Field(description="Spans already stored earlier (ignored)")
    run_ids: list[uuid.UUID]
