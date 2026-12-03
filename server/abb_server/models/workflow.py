"""Branches, background jobs, replay divergence reports and regression exports."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from abb_server.models.base import (
    Base,
    JobStatus,
    JobType,
    ReplayMode,
    ToolMode,
    created_at,
    enum_check,
    updated_at,
    uuid_pk,
)


class Branch(Base):
    """A what-if fork of a run: replay up to `fork_step_seq`, apply overrides, continue live."""

    __tablename__ = "branches"
    __table_args__ = (
        enum_check("tool_mode", ToolMode),
        enum_check("status", JobStatus),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    parent_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    fork_step_seq: Mapped[int] = mapped_column(Integer)
    overrides: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    tool_mode: Mapped[str] = mapped_column(Text, server_default=ToolMode.CACHED.value)
    status: Mapped[str] = mapped_column(Text, server_default=JobStatus.QUEUED.value)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Job(Base):
    """Postgres-backed job queue entry (claimed with SELECT ... FOR UPDATE SKIP LOCKED)."""

    __tablename__ = "jobs"
    __table_args__ = (
        enum_check("type", JobType),
        enum_check("status", JobStatus),
        Index(
            "ix_jobs_claimable",
            "type",
            "run_after",
            postgresql_where=text("status = 'queued'"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    status: Mapped[str] = mapped_column(Text, server_default=JobStatus.QUEUED.value)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, server_default="3")
    locked_by: Mapped[str | None] = mapped_column(Text)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class DivergenceReport(Base):
    """How a replayed run differs from its original."""

    __tablename__ = "divergence_reports"
    __table_args__ = (enum_check("mode", ReplayMode),)

    id: Mapped[uuid.UUID] = uuid_pk()
    original_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    replay_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), unique=True
    )
    mode: Mapped[str] = mapped_column(Text)
    diverged: Mapped[bool] = mapped_column(Boolean)
    first_divergence_seq: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str | None] = mapped_column(Text)
    alignment: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = created_at()


class RegressionExport(Base):
    """A failed run exported as a pytest regression test plus cassette."""

    __tablename__ = "regression_exports"

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(Text)
    assertion_spec: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = created_at()
