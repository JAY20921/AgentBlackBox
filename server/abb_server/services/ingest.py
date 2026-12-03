"""Trace ingest: spans -> steps, with runs upserted and aggregated.

Idempotency: ``(project_id, span_id)`` is unique and inserts use ``ON CONFLICT DO NOTHING``, so a
retried batch stores nothing new. Spans may arrive in any order. The SDK exports children before
their root, so a run row is created from whichever span arrives first and completed when the
root span arrives.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from abb_server.models import Label, LabelSource, Outcome, Run, RunStatus, Step, StepKind
from abb_server.pricing import estimate_cost
from abb_server.schemas.traces import SpanIn, TraceBatch
from agentblackbox import semconv as sc

VALID_KINDS = {k.value for k in StepKind}

# Attributes moved into dedicated step columns. Dropped from `steps.attributes` to avoid
# storing them twice. The raw LLM request/response stay in attributes (needed for replay).
_PROMOTED_ATTRS = {
    sc.ABB_INPUT,
    sc.ABB_OUTPUT,
    sc.GEN_AI_INPUT_MESSAGES,
    sc.GEN_AI_OUTPUT_MESSAGES,
    sc.GEN_AI_TOOL_CALL_ARGUMENTS,
    sc.GEN_AI_TOOL_CALL_RESULT,
}

_PARAM_ATTRS = {
    sc.GEN_AI_REQUEST_TEMPERATURE: "temperature",
    sc.GEN_AI_REQUEST_TOP_P: "top_p",
    sc.GEN_AI_REQUEST_MAX_TOKENS: "max_tokens",
    sc.GEN_AI_REQUEST_SEED: "seed",
    sc.GEN_AI_REQUEST_FREQUENCY_PENALTY: "frequency_penalty",
    sc.GEN_AI_REQUEST_PRESENCE_PENALTY: "presence_penalty",
    sc.GEN_AI_REQUEST_STOP_SEQUENCES: "stop",
}


@dataclass
class IngestResult:
    accepted: int = 0
    duplicates: int = 0
    run_ids: list[uuid.UUID] = field(default_factory=list)


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _latency_ms(span: SpanIn) -> int | None:
    if span.end_time is None:
        return None
    return max(0, round((span.end_time - span.start_time).total_seconds() * 1000))


def step_values(
    span: SpanIn, *, project_id: uuid.UUID, run_id: uuid.UUID, seq: int
) -> dict[str, Any]:
    """Map one wire span to a `steps` row."""
    attrs = span.attributes
    kind = span.kind if span.kind in VALID_KINDS else StepKind.CUSTOM.value

    if kind == StepKind.CHAT:
        step_input: Any = attrs.get(sc.GEN_AI_INPUT_MESSAGES)
        step_output: Any = attrs.get(sc.GEN_AI_OUTPUT_MESSAGES)
    elif kind in (StepKind.EXECUTE_TOOL, StepKind.MCP_CALL):
        step_input = attrs.get(sc.GEN_AI_TOOL_CALL_ARGUMENTS)
        step_output = attrs.get(sc.GEN_AI_TOOL_CALL_RESULT)
    else:
        step_input, step_output = None, None
    if step_input is None:
        step_input = attrs.get(sc.ABB_INPUT)
    if step_output is None:
        step_output = attrs.get(sc.ABB_OUTPUT)

    model = attrs.get(sc.GEN_AI_RESPONSE_MODEL) or attrs.get(sc.GEN_AI_REQUEST_MODEL)
    model = str(model) if model is not None else None
    input_tokens = _int_or_none(attrs.get(sc.GEN_AI_USAGE_INPUT_TOKENS))
    output_tokens = _int_or_none(attrs.get(sc.GEN_AI_USAGE_OUTPUT_TOKENS))
    cost = _float_or_none(attrs.get(sc.ABB_COST_USD))
    if cost is None:
        cost = estimate_cost(
            attrs.get(sc.GEN_AI_REQUEST_MODEL) or model, input_tokens, output_tokens
        )

    params = {name: attrs[key] for key, name in _PARAM_ATTRS.items() if key in attrs} or None
    error = span.error
    if error is None and span.status == "error":
        error = {"type": attrs.get(sc.ERROR_TYPE) or "error", "message": None}
    provider = attrs.get(sc.GEN_AI_PROVIDER_NAME) or attrs.get("gen_ai.system")
    tool_call_id = attrs.get(sc.GEN_AI_TOOL_CALL_ID)

    return {
        "project_id": project_id,
        "run_id": run_id,
        "span_id": span.span_id,
        "parent_span_id": span.parent_span_id,
        "seq": seq,
        "kind": kind,
        "name": span.name,
        "model": model,
        "provider": str(provider) if provider is not None else None,
        "params": params,
        "input": step_input,
        "output": step_output,
        "tool_call_id": str(tool_call_id) if tool_call_id is not None else None,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": cost,
        "started_at": span.start_time,
        "ended_at": span.end_time,
        "latency_ms": _latency_ms(span),
        "error": error,
        "cache_key": attrs.get(sc.ABB_CACHE_KEY),
        "attributes": {k: v for k, v in attrs.items() if k not in _PROMOTED_ATTRS},
    }


async def _assign_missing_seqs(
    session: AsyncSession, spans: list[SpanIn], run_id: uuid.UUID
) -> dict[str, int]:
    """Sequence numbers for spans from non-AgentBlackBox SDKs (no ``abb.seq``): by start time."""
    seqs: dict[str, int] = {}
    missing = []
    for span in spans:
        seq = _int_or_none(span.attributes.get(sc.ABB_SEQ))
        if seq is None:
            missing.append(span)
        else:
            seqs[span.span_id] = seq
    if missing:
        current_max = await session.scalar(select(func.max(Step.seq)).where(Step.run_id == run_id))
        start = max([current_max if current_max is not None else -1, *seqs.values()]) + 1
        for offset, span in enumerate(sorted(missing, key=lambda s: s.start_time)):
            seqs[span.span_id] = start + offset
    return seqs


def _root_run_values(root: SpanIn) -> dict[str, Any]:
    attrs = root.attributes
    if root.status == "error":
        run_status = RunStatus.ERROR.value
    elif root.end_time is not None:
        run_status = RunStatus.OK.value
    else:
        run_status = RunStatus.RUNNING.value
    tags = attrs.get(sc.ABB_RUN_TAGS)
    meta = attrs.get(sc.ABB_RUN_METADATA)
    return {
        "name": root.name,
        "status": run_status,
        "started_at": root.start_time,
        "ended_at": root.end_time,
        "latency_ms": _latency_ms(root),
        "input": attrs.get(sc.ABB_INPUT),
        "output": attrs.get(sc.ABB_OUTPUT),
        "tags": [str(t) for t in tags] if isinstance(tags, list) else [],
        "meta": meta if isinstance(meta, dict) else {},
    }


async def _replay_of(
    session: AsyncSession, project_id: uuid.UUID, run_id: uuid.UUID, value: Any
) -> uuid.UUID | None:
    """The original run of a replay, if ``value`` names another run in the same project."""
    try:
        original = uuid.UUID(str(value))
    except ValueError:
        return None
    if original == run_id:
        return None
    return await session.scalar(
        select(Run.id).where(Run.id == original, Run.project_id == project_id)
    )


async def _apply_root(
    session: AsyncSession, project_id: uuid.UUID, run_id: uuid.UUID, root: SpanIn
) -> None:
    values = _root_run_values(root)
    replay_of = root.attributes.get(sc.ABB_REPLAY_OF)
    if replay_of is not None:
        original = await _replay_of(session, project_id, run_id, replay_of)
        if original is not None:
            values["replay_of"] = original
    outcome = root.attributes.get(sc.ABB_RUN_OUTCOME)
    if outcome in (Outcome.PASS.value, Outcome.FAIL.value):
        values["outcome"] = outcome
        values["outcome_source"] = LabelSource.ASSERTION.value
        reason = root.attributes.get(sc.ABB_RUN_OUTCOME_REASON)
        label = pg_insert(Label).values(
            run_id=run_id,
            source=LabelSource.ASSERTION.value,
            value=outcome,
            reason=str(reason) if reason is not None else None,
            created_by="sdk",
        )
        await session.execute(
            label.on_conflict_do_update(
                constraint="uq_labels_run_id_source_judge_config_id",
                set_={"value": label.excluded.value, "reason": label.excluded.reason},
            )
        )
    await session.execute(update(Run).where(Run.id == run_id).values(**values))


_AGGREGATE_SQL = text(
    """
    UPDATE runs SET
        input_tokens = agg.input_tokens,
        output_tokens = agg.output_tokens,
        cost_usd = agg.cost_usd,
        step_count = agg.step_count,
        model_primary = COALESCE(agg.model_primary, runs.model_primary),
        started_at = LEAST(runs.started_at, agg.min_started),
        updated_at = now()
    FROM (
        SELECT
            run_id,
            COALESCE(sum(input_tokens), 0) AS input_tokens,
            COALESCE(sum(output_tokens), 0) AS output_tokens,
            COALESCE(sum(cost_usd), 0) AS cost_usd,
            count(*) FILTER (WHERE parent_span_id IS NOT NULL) AS step_count,
            mode() WITHIN GROUP (ORDER BY model) FILTER (WHERE kind = 'chat') AS model_primary,
            min(started_at) AS min_started
        FROM steps
        WHERE run_id = ANY(:run_ids)
        GROUP BY run_id
    ) AS agg
    WHERE runs.id = agg.run_id
    """
)


async def ingest_batch(
    session: AsyncSession, project_id: uuid.UUID, batch: TraceBatch
) -> IngestResult:
    by_trace: dict[str, list[SpanIn]] = defaultdict(list)
    seen: set[str] = set()
    duplicates_in_batch = 0
    for span in batch.spans:
        if span.span_id in seen:
            duplicates_in_batch += 1
            continue
        seen.add(span.span_id)
        by_trace[span.trace_id].append(span)

    # 1. Make sure every run exists.
    run_rows = [
        {
            "project_id": project_id,
            "trace_id": trace_id,
            "started_at": min(s.start_time for s in spans),
            "status": RunStatus.RUNNING.value,
        }
        for trace_id, spans in by_trace.items()
    ]
    await session.execute(
        pg_insert(Run)
        .values(run_rows)
        .on_conflict_do_nothing(index_elements=["project_id", "trace_id"])
    )
    found = await session.execute(
        select(Run.trace_id, Run.id).where(
            Run.project_id == project_id, Run.trace_id.in_(list(by_trace))
        )
    )
    run_ids: dict[str, uuid.UUID] = {trace_id: run_id for trace_id, run_id in found.all()}

    # 2. Insert steps, skipping ones already stored.
    step_rows: list[dict[str, Any]] = []
    for trace_id, spans in by_trace.items():
        run_id = run_ids[trace_id]
        seqs = await _assign_missing_seqs(session, spans, run_id)
        step_rows += [
            step_values(s, project_id=project_id, run_id=run_id, seq=seqs[s.span_id]) for s in spans
        ]
    inserted = set(
        (
            await session.execute(
                pg_insert(Step)
                .values(step_rows)
                .on_conflict_do_nothing(index_elements=["project_id", "span_id"])
                .returning(Step.span_id)
            )
        ).scalars()
    )

    # 3. Root spans complete their run; 4. aggregates are recomputed for touched runs.
    touched: list[uuid.UUID] = []
    for trace_id, spans in by_trace.items():
        new_spans = [s for s in spans if s.span_id in inserted]
        if not new_spans:
            continue
        run_id = run_ids[trace_id]
        touched.append(run_id)
        for root in (s for s in new_spans if s.parent_span_id is None):
            await _apply_root(session, project_id, run_id, root)
    if touched:
        await session.execute(_AGGREGATE_SQL, {"run_ids": touched})
    await session.commit()

    return IngestResult(
        accepted=len(inserted),
        duplicates=len(seen) - len(inserted) + duplicates_in_batch,
        run_ids=[run_ids[t] for t in by_trace],
    )
