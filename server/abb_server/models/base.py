"""Declarative base, naming conventions and shared column helpers."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, MetaData, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Stable constraint names keep Alembic autogenerate diffs deterministic.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Dimension of failure-signature embeddings (bge-small-en-v1.5).
EMBEDDING_DIM = 384


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


def enum_check(column: str, values: type[enum.StrEnum], name: str | None = None) -> CheckConstraint:
    """CHECK constraint restricting a text column to the values of a StrEnum.

    Text + CHECK is used instead of native PG enums because enums are painful to evolve in
    migrations.
    """
    allowed = ", ".join(f"'{v.value}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=name or f"{column}_valid")


# ------------------------------------------------------------------ enums


class RunStatus(enum.StrEnum):
    RUNNING = "running"
    OK = "ok"
    ERROR = "error"


class Outcome(enum.StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class StepKind(enum.StrEnum):
    INVOKE_AGENT = "invoke_agent"
    CHAT = "chat"
    EXECUTE_TOOL = "execute_tool"
    MCP_CALL = "mcp_call"
    CUSTOM = "custom"


class JobType(enum.StrEnum):
    REPLAY = "replay"
    BRANCH = "branch"
    EMBED = "embed"
    CLUSTER = "cluster"
    JUDGE = "judge"
    CALIBRATE = "calibrate"
    NAME_CLUSTERS = "name_clusters"


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class ToolMode(enum.StrEnum):
    CACHED = "cached"
    LIVE = "live"


class LabelSource(enum.StrEnum):
    HUMAN = "human"
    ASSERTION = "assertion"
    JUDGE = "judge"


class LabelValue(enum.StrEnum):
    PASS = "pass"
    FAIL = "fail"


class ReplayMode(enum.StrEnum):
    TOOLS = "tools"
    FULL = "full"
