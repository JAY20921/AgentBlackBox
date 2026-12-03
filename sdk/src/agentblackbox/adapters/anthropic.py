"""Instrument Anthropic-compatible clients.

    client = abb.wrap_anthropic(Anthropic())   # or AsyncAnthropic()

Patches ``client.messages.create`` on that instance (including ``stream=True``). The
``client.messages.stream(...)`` helper is not instrumented; use ``create(..., stream=True)``.
Calls made outside a run are not recorded.
"""

from __future__ import annotations

import json
from typing import Any, TypeVar

from agentblackbox.adapters._stream import (
    WRAPPED_MARKER,
    instrument_create,
    is_async_resource,
    iterate,
)
from agentblackbox.llm import finish_chat_span, start_chat_span
from agentblackbox.messages import anthropic_input_messages, anthropic_output_messages
from agentblackbox.serialize import to_jsonable
from agentblackbox.tracing import Span

C = TypeVar("C")

API = "anthropic.messages"


def _start(kwargs: dict[str, Any], provider: str) -> Span:
    return start_chat_span(
        provider=provider,
        model=kwargs.get("model"),
        request=to_jsonable(kwargs),
        input_messages=anthropic_input_messages(kwargs.get("messages"), kwargs.get("system")),
    )


def _finish(span: Span, response: Any) -> None:
    data = to_jsonable(response)
    if not isinstance(data, dict):
        data = {"raw": data}
    usage = data.get("usage") or {}
    finish_chat_span(
        span,
        response=data,
        output_messages=anthropic_output_messages(data),
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        response_model=data.get("model"),
        response_id=data.get("id"),
    )


class _StreamAccumulator:
    """Rebuilds a ``message`` dict from Messages API stream events."""

    def __init__(self) -> None:
        self.message: dict[str, Any] = {"type": "message", "role": "assistant", "content": []}
        self.blocks: dict[int, dict[str, Any]] = {}
        self.partial_json: dict[int, str] = {}

    def add(self, event: Any) -> None:
        data = to_jsonable(event)
        if not isinstance(data, dict):
            return
        kind = data.get("type")
        if kind == "message_start":
            msg = data.get("message") or {}
            self.message.update({k: v for k, v in msg.items() if k != "content"})
        elif kind == "content_block_start":
            self.blocks[data.get("index", 0)] = dict(data.get("content_block") or {})
        elif kind == "content_block_delta":
            index = data.get("index", 0)
            block = self.blocks.setdefault(index, {"type": "text", "text": ""})
            delta = data.get("delta") or {}
            if delta.get("type") == "text_delta":
                block["text"] = (block.get("text") or "") + delta.get("text", "")
            elif delta.get("type") == "input_json_delta":
                self.partial_json[index] = self.partial_json.get(index, "") + delta.get(
                    "partial_json", ""
                )
        elif kind == "message_delta":
            delta = data.get("delta") or {}
            self.message.update({k: v for k, v in delta.items() if v is not None})
            usage = dict(self.message.get("usage") or {})
            usage.update(data.get("usage") or {})
            self.message["usage"] = usage

    def response(self) -> dict[str, Any]:
        for index, raw in self.partial_json.items():
            try:
                self.blocks[index]["input"] = json.loads(raw) if raw else {}
            except (ValueError, KeyError):
                self.blocks.setdefault(index, {})["input"] = raw
        message = dict(self.message)
        message["content"] = [block for _, block in sorted(self.blocks.items())]
        return message


def _build_response(raw: dict[str, Any]) -> Any:
    """A recorded ``message`` dict as a typed ``Message`` (full-mode replay)."""
    from anthropic.types import Message

    return Message.model_validate(raw)


def _stream_events(raw: dict[str, Any]) -> list[dict[str, Any]]:
    usage = dict(raw.get("usage") or {})
    start_usage = {**usage, "input_tokens": usage.get("input_tokens") or 0, "output_tokens": 0}
    message = {
        **{k: v for k, v in raw.items() if k not in ("content", "stop_reason", "stop_sequence")},
        "type": "message",
        "role": raw.get("role") or "assistant",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": start_usage,
    }
    events: list[dict[str, Any]] = [{"type": "message_start", "message": message}]
    for index, block in enumerate(raw.get("content") or []):
        kind = block.get("type")
        if kind == "text":
            events.append(
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "text", "text": ""},
                }
            )
            delta: dict[str, Any] | None = {"type": "text_delta", "text": block.get("text", "")}
        elif kind == "tool_use":
            events.append(
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {**block, "input": {}},
                }
            )
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block.get("input"))}
        else:
            events.append({"type": "content_block_start", "index": index, "content_block": block})
            delta = None
        if delta is not None:
            events.append({"type": "content_block_delta", "index": index, "delta": delta})
        events.append({"type": "content_block_stop", "index": index})
    events.append(
        {
            "type": "message_delta",
            "delta": {
                "stop_reason": raw.get("stop_reason"),
                "stop_sequence": raw.get("stop_sequence"),
            },
            "usage": {"output_tokens": usage.get("output_tokens") or 0},
        }
    )
    events.append({"type": "message_stop"})
    return events


def _build_stream(raw: dict[str, Any], is_async: bool) -> Any:
    """A recorded message as Messages API stream events (full-mode replay of ``stream=True``)."""
    from anthropic.types import RawMessageStreamEvent
    from pydantic import TypeAdapter

    adapter: TypeAdapter[Any] = TypeAdapter(RawMessageStreamEvent)
    return iterate([adapter.validate_python(e) for e in _stream_events(raw)], is_async)


def wrap_anthropic(client: C, *, provider: str = "anthropic") -> C:
    """Instrument ``client.messages.create`` (sync or async client). Idempotent."""
    messages: Any = client.messages  # type: ignore[attr-defined]
    if getattr(messages.create, WRAPPED_MARKER, False):
        return client
    messages.create = instrument_create(
        messages.create,
        api=API,
        is_async=is_async_resource(messages),
        start=lambda kwargs: _start(kwargs, provider),
        finish=_finish,
        accumulator_factory=_StreamAccumulator,
        build_response=_build_response,
        build_stream=_build_stream,
    )
    return client
