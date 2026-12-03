"""Replay divergence: align a replay's steps with the original run's and find where they part.

Steps are aligned by *signature* with a longest-matching-blocks sequence alignment (difflib):
an LLM call's signature is just ``chat`` (so a changed model still aligns), a tool call's is
``(kind, tool name)``. Aligned pairs are then compared by content.

Divergence kinds, for the first differing step:
    different_response   an LLM call returned different text or tool calls
    cassette_miss        the replay made a call that is not in the cassette (strict policy)
    different_tool       a different tool was called at this point
    different_step       a different kind of step happened at this point
    different_args       the same tool was called with different arguments
    different_result     the same tool call returned a different result (live replay)
    different_status     one side failed and the other did not
    missing_step         the replay stopped before this original step
    extra_step           the replay made a step the original did not
    different_final_output   all steps match but the run output differs
"""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from agentblackbox.cassette import canonical_json, digest_of_key

COMPARED_KINDS = frozenset({"chat", "execute_tool", "mcp_call", "custom"})
TOOL_KINDS = frozenset({"execute_tool", "mcp_call"})
CASSETTE_MISS = "CassetteMiss"
SIMILARITY_CHARS = 20_000


@dataclass(frozen=True)
class StepView:
    """The parts of a step that alignment and comparison need."""

    seq: int
    kind: str
    name: str
    input: Any = None
    output: Any = None
    error_type: str | None = None
    cache_key: str | None = None

    @property
    def signature(self) -> tuple[str, ...]:
        return ("chat",) if self.kind == "chat" else (self.kind, self.name)


@dataclass
class Divergence:
    diverged: bool
    first_index: int | None
    first_seq: int | None
    kind: str | None
    alignment: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)


def similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    return round(
        difflib.SequenceMatcher(None, a[:SIMILARITY_CHARS], b[:SIMILARITY_CHARS]).ratio(), 4
    )


def _text(value: Any) -> str:
    return value if isinstance(value, str) else canonical_json(value)


def chat_content(output: Any) -> tuple[str, list[tuple[str, str]]]:
    """Text and ``(tool name, canonical arguments)`` pairs of normalized output messages."""
    texts: list[str] = []
    calls: list[tuple[str, str]] = []
    for message in output if isinstance(output, list) else []:
        for part in message.get("parts") or [] if isinstance(message, dict) else []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                texts.append(str(part.get("content") or ""))
            elif part.get("type") == "tool_call":
                calls.append((str(part.get("name")), canonical_json(part.get("arguments"))))
    return "\n".join(texts), calls


def _render_chat(text: str, calls: list[tuple[str, str]]) -> str:
    return "\n".join([text, *(f"{name}({args})" for name, args in calls)])


def _same_args(a: StepView, b: StepView) -> bool:
    da, db = digest_of_key(a.cache_key), digest_of_key(b.cache_key)
    if da is not None and db is not None:
        return da == db  # digests honour the SDK's argument normalizers
    return canonical_json(a.input) == canonical_json(b.input)


def compare(a: StepView, b: StepView) -> tuple[str | None, float | None, str | None]:
    """``(divergence kind or None, similarity, detail)`` for two steps with equal signatures."""
    if b.error_type == CASSETTE_MISS and a.error_type != CASSETTE_MISS:
        return "cassette_miss", None, None
    if a.kind == "chat":
        text_a, calls_a = chat_content(a.output)
        text_b, calls_b = chat_content(b.output)
        if (text_a, calls_a) != (text_b, calls_b):
            detail = "tool calls differ" if calls_a != calls_b else "response text differs"
            sim = similarity(_render_chat(text_a, calls_a), _render_chat(text_b, calls_b))
            return "different_response", sim, detail
    elif a.kind in TOOL_KINDS and not _same_args(a, b):
        return (
            "different_args",
            similarity(_text(a.input), _text(b.input)),
            None,
        )
    if a.error_type != b.error_type:
        return (
            "different_status",
            None,
            f"original: {a.error_type or 'ok'}, replay: {b.error_type or 'ok'}",
        )
    if a.kind in TOOL_KINDS and canonical_json(a.output) != canonical_json(b.output):
        return (
            "different_result",
            similarity(_text(a.output), _text(b.output)),
            None,
        )
    return None, None, None


def _row(
    status: str,
    kind: str | None,
    a: StepView | None,
    b: StepView | None,
    sim: float | None = None,
    detail: str | None = None,
) -> dict[str, Any]:
    step = a or b
    assert step is not None
    return {
        "status": status,
        "kind": kind,
        "original_seq": a.seq if a else None,
        "replay_seq": b.seq if b else None,
        "step_kind": step.kind,
        "name": a.name if a else None,
        "replay_name": b.name if b else None,
        "similarity": sim,
        "detail": detail,
    }


def align(original: Sequence[StepView], replay: Sequence[StepView]) -> list[dict[str, Any]]:
    a = sorted((s for s in original if s.kind in COMPARED_KINDS), key=lambda s: s.seq)
    b = sorted((s for s in replay if s.kind in COMPARED_KINDS), key=lambda s: s.seq)
    matcher = difflib.SequenceMatcher(
        None, [s.signature for s in a], [s.signature for s in b], autojunk=False
    )
    rows: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for x, y in zip(a[i1:i2], b[j1:j2], strict=True):
                kind, sim, detail = compare(x, y)
                rows.append(_row("different" if kind else "match", kind, x, y, sim, detail))
            continue
        left, right = a[i1:i2], b[j1:j2]
        paired = min(len(left), len(right)) if tag == "replace" else 0
        for x, y in zip(left[:paired], right[:paired], strict=True):
            both_tools = x.kind in TOOL_KINDS and y.kind in TOOL_KINDS
            kind = "different_tool" if both_tools else "different_step"
            detail = f"{x.name} → {y.name}"
            if y.error_type == CASSETTE_MISS:
                kind, detail = "cassette_miss", None
            rows.append(_row("different", kind, x, y, None, detail))
        for x in left[paired:]:
            rows.append(_row("missing", "missing_step", x, None))
        for y in right[paired:]:
            rows.append(_row("extra", "extra_step", None, y))
    return rows


def compute_divergence(
    original: Sequence[StepView],
    replay: Sequence[StepView],
    *,
    original_output: Any = None,
    replay_output: Any = None,
) -> Divergence:
    rows = align(original, replay)
    first = next((i for i, row in enumerate(rows) if row["status"] != "match"), None)
    output_a, output_b = _text(original_output), _text(replay_output)
    output_match = output_a == output_b
    counts = {
        status: sum(1 for r in rows if r["status"] == status)
        for status in ("match", "different", "missing", "extra")
    }
    summary: dict[str, Any] = {
        "matched": counts["match"],
        "different": counts["different"],
        "missing": counts["missing"],
        "extra": counts["extra"],
        "output_match": output_match,
        "output_similarity": similarity(output_a, output_b),
        "first_divergence_index": first,
    }
    if first is not None:
        row = rows[first]
        seq = row["original_seq"] if row["original_seq"] is not None else row["replay_seq"]
        return Divergence(True, first, seq, row["kind"], rows, summary)
    if not output_match:
        return Divergence(True, None, None, "different_final_output", rows, summary)
    return Divergence(False, None, None, None, rows, summary)
