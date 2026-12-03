"""Shared helpers for recording LLM calls as ``chat`` spans (used by all adapters)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentblackbox import semconv as sc
from agentblackbox.tracing import Span, start_span

TOOL_DEFINITION_KEYS = ("tools", "functions")


def start_chat_span(
    *,
    provider: str,
    model: str | None,
    request: Mapping[str, Any],
    input_messages: list[dict[str, Any]],
    parent: Span | None = None,
) -> Span:
    """Start a ``chat`` span with request attributes. No-op span outside a run."""
    span = start_span(f"chat {model or 'unknown'}", sc.Kind.CHAT, parent=parent)
    if not span.recording:
        return span
    span.set_attribute(sc.GEN_AI_PROVIDER_NAME, provider)
    span.set_attribute(sc.GEN_AI_REQUEST_MODEL, model)
    for key, attr in sc.REQUEST_PARAM_ATTRS.items():
        if key in request:
            span.set_attribute(attr, request[key])
    for key in TOOL_DEFINITION_KEYS:
        if request.get(key):
            span.set_attribute(sc.GEN_AI_TOOL_DEFINITIONS, request[key])
    if request.get("stream"):
        span.set_attribute(sc.ABB_STREAMING, True)
    span.set_attribute(sc.GEN_AI_INPUT_MESSAGES, input_messages)
    # Raw request, untruncated, for deterministic replay.
    span.set_attribute(sc.ABB_LLM_REQUEST, dict(request), max_chars=None)
    return span


def finish_chat_span(
    span: Span,
    *,
    response: Mapping[str, Any],
    output_messages: list[dict[str, Any]],
    input_tokens: int | None,
    output_tokens: int | None,
    response_model: str | None,
    response_id: str | None,
) -> None:
    if not span.recording:
        return
    span.set_attribute(sc.GEN_AI_OUTPUT_MESSAGES, output_messages)
    reasons = [m["finish_reason"] for m in output_messages if m.get("finish_reason")]
    if reasons:
        span.set_attribute(sc.GEN_AI_RESPONSE_FINISH_REASONS, reasons)
    span.set_attribute(sc.GEN_AI_USAGE_INPUT_TOKENS, input_tokens)
    span.set_attribute(sc.GEN_AI_USAGE_OUTPUT_TOKENS, output_tokens)
    span.set_attribute(sc.GEN_AI_RESPONSE_MODEL, response_model)
    span.set_attribute(sc.GEN_AI_RESPONSE_ID, response_id)
    span.set_attribute(sc.ABB_LLM_RESPONSE, dict(response), max_chars=None)
