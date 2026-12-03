"""Instrument Anthropic-compatible clients.

    client = abb.wrap_anthropic(Anthropic())   # or AsyncAnthropic()

Patches ``client.messages.create`` on that instance (including ``stream=True``). The
``client.messages.stream(...)`` helper is not instrumented; use ``create(..., stream=True)``.
Calls made outside a run are not recorded.
"""

from __future__ import annotations

import json
from typing import Any, TypeVar

from agentblackbox.adapters._stream import WRAPPED_MARKER, instrument_create
from agentblackbox.llm import finish_chat_span, start_chat_span
from agentblackbox.messages import anthropic_input_messages, anthropic_output_messages
from agentblackbox.serialize import to_jsonable
from agentblackbox.tracing import Span

C = TypeVar("C")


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


def wrap_anthropic(client: C, *, provider: str = "anthropic") -> C:
    """Instrument ``client.messages.create`` (sync or async client). Idempotent."""
    messages: Any = client.messages  # type: ignore[attr-defined]
    if getattr(messages.create, WRAPPED_MARKER, False):
        return client
    messages.create = instrument_create(
        messages.create,
        lambda kwargs: _start(kwargs, provider),
        _finish,
        _StreamAccumulator,
    )
    return client
