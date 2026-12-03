"""Labels, failure embeddings, clustering, judge configs and calibration."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    Double,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from abb_server.models.base import (
    EMBEDDING_DIM,
    Base,
    LabelSource,
    LabelValue,
    created_at,
    enum_check,
    uuid_pk,
)


class JudgeConfig(Base):
    __tablename__ = "judge_configs"
    __table_args__ = (UniqueConstraint("project_id", "name", "version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    rubric: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = created_at()


class Label(Base):
    """A pass/fail verdict on a run from a human, an assertion, or a judge."""

    __tablename__ = "labels"
    __table_args__ = (
        # One label per (run, source, judge config); NULL judge_config_id counts as a value.
        UniqueConstraint("run_id", "source", "judge_config_id", postgresql_nulls_not_distinct=True),
        enum_check("source", LabelSource),
        enum_check("value", LabelValue),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)
    score: Mapped[float | None] = mapped_column(Double)
    reason: Mapped[str | None] = mapped_column(Text)
    judge_config_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("judge_configs.id", ondelete="CASCADE")
    )
    created_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class FailureEmbedding(Base):
    __tablename__ = "failure_embeddings"
    __table_args__ = (
        Index(
            "ix_failure_embeddings_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
    )
    signature_text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[Any] = mapped_column(Vector(EMBEDDING_DIM))
    model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class ClusteringSnapshot(Base):
    __tablename__ = "clustering_snapshots"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    algorithm: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    n_runs: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = created_at()


class Cluster(Base):
    __tablename__ = "clusters"

    id: Mapped[uuid.UUID] = uuid_pk()
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clustering_snapshots.id", ondelete="CASCADE"), index=True
    )
    # Stays the same across snapshots when centroids match, which keeps trend lines continuous.
    stable_key: Mapped[str] = mapped_column(Text, index=True)
    label: Mapped[int] = mapped_column(Integer)
    name: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    size: Mapped[int] = mapped_column(Integer, server_default="0")
    centroid: Mapped[Any | None] = mapped_column(Vector(EMBEDDING_DIM))
    created_at: Mapped[datetime] = created_at()


class ClusterMember(Base):
    __tablename__ = "cluster_members"

    cluster_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clusters.id", ondelete="CASCADE"), primary_key=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    distance: Mapped[float | None] = mapped_column(Double)
    is_exemplar: Mapped[bool] = mapped_column(Boolean, server_default="false")


class CalibrationSet(Base):
    __tablename__ = "calibration_sets"

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(Text)
    run_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}")
    created_at: Mapped[datetime] = created_at()


class CalibrationReport(Base):
    __tablename__ = "calibration_reports"

    id: Mapped[uuid.UUID] = uuid_pk()
    set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("calibration_sets.id", ondelete="CASCADE"), index=True
    )
    judge_config_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("judge_configs.id", ondelete="CASCADE"), index=True
    )
    n: Mapped[int] = mapped_column(Integer)
    kappa: Mapped[float | None] = mapped_column(Double)
    precision: Mapped[float | None] = mapped_column(Double)
    recall: Mapped[float | None] = mapped_column(Double)
    f1: Mapped[float | None] = mapped_column(Double)
    accuracy: Mapped[float | None] = mapped_column(Double)
    ci: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    confusion: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    disagreements: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    reliable: Mapped[bool] = mapped_column(Boolean)
    warnings: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    created_at: Mapped[datetime] = created_at()
